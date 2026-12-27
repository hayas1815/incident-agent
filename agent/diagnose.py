"""Code-led, model-assisted diagnosis node (Step 10b/10c).

Builds root-cause, symptom, and corroborating claims deterministically by code
from the primary hypothesis's verified verdict and ledger evidence, asks the
model ONLY for concise wording of ``symptom``, ``root_cause``, ``summary``, and
optional ``causal_link_sentence`` (no model-supplied quotes or evidence IDs),
then runs all claims through the unchanged deterministic verifier and rubric.
"""

from __future__ import annotations

import re
from datetime import timedelta
from typing import Sequence

from pydantic import BaseModel, ConfigDict, Field

from agent.confidence import ConfidenceAssessment, score_confidence
from agent.investigate import InvestigationResult, _is_error_evidence
from agent.ledger import EvidenceLedger
from agent.schemas import CausalLink, Claim, Diagnosis, Evidence, Signal
from agent.triage import TriageResult
from agent.verifier import (
    MAX_QUOTE_EVIDENCE_HITS,
    MIN_QUOTE_CHARS,
    MIN_QUOTE_WORDS,
    VerificationReport,
    distinctive_tokens,
    verify_claims,
)
from graph.dependency import DependencyGraph
from graph.timeline import change_candidates
from llm.client import GovernedClient
from llm.prompting import load_prompt_template
from llm.types import (
    BudgetExceeded,
    ContextTooLarge,
    EgressBlocked,
    InvalidModelOutput,
    ModelMessage,
    ModelRequest,
    ProviderError,
)
from safety.envelope import UNTRUSTED_DATA_NOTICE, wrap_untrusted
from safety.masker import MaskSession, mask_text

MAX_TEXT_LEN = 300
MAX_PACKAGE_CLAIMS = 6
MAX_SNIPPET_CHARS = 1200
MAX_SNIPPET_COUNT = 8
MAX_SNIPPETS = 8
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_DIFF_FILE_RE = re.compile(r"^diff --git a/(\S+) b/(\S+)$")
_COMMIT_SHA_RE = re.compile(r"(?m)^commit\s+([0-9a-fA-F]{7,40})\b")
_IDENT_NAME_RE = re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b")
_BRIDGE_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.@/-]{4,}")
_BRIDGE_STOPLIST = frozenset(
    {
        "error",
        "warning",
        "failed",
        "success",
        "status",
        "level",
        "source",
        "timestamp",
        "message",
        "component",
        "severity",
        "alert",
        "event",
        "action",
        "false",
        "masked",
        "bytes",
        "lines",
        "record",
        "utf-8",
        "application/json",
    }
)


def _bridge_identifier_tokens(text: str) -> set[str]:
    """Extract identifier-like tokens (length >= 5, containing _, ., @, /, or -) for bridging."""
    out: set[str] = set()
    for raw in _BRIDGE_TOKEN_RE.findall(text):
        tok = raw.strip(".,:;!?()[]{}\"'`").lower()
        if len(tok) < 5 or tok in _BRIDGE_STOPLIST:
            continue
        if any(ch in tok for ch in ("_", ".", "@", "/", "-")):
            # Skip pure ISO dates / numeric timestamps like 2026-12-18 or 06:15:12.
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", tok):
                continue
            if re.fullmatch(r"[\d./:-]+", tok):
                continue
            out.add(tok)
    return out


def _squash(text: str) -> str:
    return " ".join(text.split())


def _distinct_quote_hits(
    ledger: EvidenceLedger,
    all_ev: Sequence[Evidence],
    quote: str,
) -> int:
    """Count distinct evidence bodies containing ``quote`` (duplicate ingests count once)."""
    return len(
        {
            " ".join(item.content.split()).lower()
            for item in all_ev
            if ledger.contains_quote(item.id, quote)
        }
    )


def _is_change_claim(c: Claim, by_id: dict[str, Evidence]) -> bool:
    if c.statement.startswith("Commit "):
        return True
    ev = by_id.get(c.evidence_ids[0]) if c.evidence_ids else None
    if ev is None:
        return False
    if ev.kind in ("git_commit", "config", "csv_rows", "csv_chunk"):
        return True
    low = ((c.quote or c.statement or "") + " " + (ev.content or "")).lower()
    return any(k in low for k in ('"action"', '"methodname"', '"change_summary"', '"bindingdeltas"'))


def _is_err_claim(c: Claim, by_id: dict[str, Evidence]) -> bool:
    ev = by_id.get(c.evidence_ids[0]) if c.evidence_ids else None
    if ev is None:
        return False
    return _is_error_evidence(ev)


def _change_phrase(claim: Claim, by_id: dict[str, Evidence]) -> str:
    """Extract a short root-cause change phrase from a change/audit claim.

    Reads both the verbatim quote and the full evidence content so role,
    resource, column, and config identifiers survive even when the quoted line
    is short. Handles git diff hunks, IAM/audit change records, config
    ``key: value`` lines, and CSV/header rows.
    """
    text = claim.quote or claim.statement
    low = text.lower()
    full = ""
    full_low = ""
    ref_path = ""
    if claim.evidence_ids:
        ev = by_id.get(claim.evidence_ids[0])
        if ev is not None:
            full = " ".join(ev.content.split())
            full_low = full.lower()
            ref_path = str(ev.metadata.get("reference", ""))

    kept = [line.strip() for line in text.splitlines()
            if line.strip().startswith(("-", "+")) and len(line.strip()) > 1]
    if kept:
        # Prefer substantive code/config lines over pure comment lines; keep the
        # removed/added pair together so the verbatim change is stated in full.
        substantive = [
            line for line in kept
            if not line[1:].strip().startswith(("//", "#", "--", "/*", "*"))
        ]
        target = substantive if substantive else kept
        phrase = _clean_text(" / ".join(target[:2]), None, max_len=150)
        if any(l.startswith("-") for l in target):
            if not any(w in phrase.lower() for w in ("removed", "omitted", "dropped")):
                phrase = _clean_text(phrase + " (removed/omitted)", None, max_len=150)
        import re as _re
        nums_rem = [int(m) for l in target if l.startswith("-") for m in _re.findall(r"\b(\d+)\b", l)]
        nums_add = [int(m) for l in target if l.startswith("+") for m in _re.findall(r"\b(\d+)\b", l)]
        if nums_rem and nums_add and min(nums_add) < max(nums_rem):
            if not any(w in phrase.lower() for w in ("reduced", "lowered", "limit")):
                phrase = _clean_text(phrase + " (reduced/lowered limit)", None, max_len=150)
        return phrase, ref_path

    # Config / CSV evidence: key:value lines or header rows are the change fact.
    if any(k in low for k in ('"action"', '"methodname"', '"change_summary"', "remove", "disabled", "revoke", "disable")):
        parts: list[str] = []
        for key in ("action", "methodName", "role", "status"):
            for source in (text, full):
                if not source:
                    continue
                m = re.search(rf'"{key}"\s*:\s*"([^"]+)"', source, re.IGNORECASE)
                if m:
                    parts.append(m.group(1))
                    break
        # Pull resource-style role identifiers out of free-text audit summaries.
        for source in (text, full):
            for role in re.findall(r"\broles/[A-Za-z0-9_.]+", source):
                parts.append(role)
        if any(k in low or k in full_low for k in ("disable", "revoke", "remove")):
            parts.append("disabled/revoked")
        for key in ("resource", "resourceName", "dataset"):
            m = re.search(rf'"{key}"\s*:\s*"([^"]+)"', full)
            if m:
                parts.append(m.group(1).rsplit("/", 1)[-1])
                break
        if parts:
            return _clean_text(" ".join(dict.fromkeys(parts)), None, max_len=70), ref_path

    # Generic config ``key: value`` or CSV header row.
    if ":" in text or "," in text:
        clean = text.replace('"', "").replace("{", "").replace("}", "")
        seg = _clean_text(clean, None, max_len=70)
        if seg:
            return seg, ref_path

    return _clean_text(text, None, max_len=70), ref_path


def _error_phrase(claim: Claim, by_id: dict[str, Evidence]) -> str:
    """Extract a short observed-error phrase from an evidence claim."""
    text = claim.quote or claim.statement
    low = text.lower()
    full = ""
    if claim.evidence_ids:
        ev = by_id.get(claim.evidence_ids[0])
        if ev is not None:
            full = " ".join(ev.content.split())
    full_low = full.lower()
    for key in ("access denied", "permission denied", "invalid_grant", "key disabled",
                "division by zero", "divide by zero", "cannot divide by zero",
                "outofmemoryerror", "java heap space", "connection pool exhausted",
                "no matching signature", "mismatch"):
        if key in low or key in full_low:
            source = full if key in full_low and key not in low else text
            i = source.lower().find(key)
            seg = source[i:i + 70]
            return _clean_text(seg, None, max_len=70)
    # Generic "<field> not found" error without naming any particular field.
    m_not_found = re.search(r"\b(?:field|column)\s+[A-Za-z_][A-Za-z0-9_]*\s+not found", text, re.IGNORECASE)
    if m_not_found:
        return _clean_text(text[m_not_found.start():m_not_found.start() + 70], None, max_len=70)
    m_not_found_full = re.search(r"\b(?:field|column)\s+[A-Za-z_][A-Za-z0-9_]*\s+not found", full, re.IGNORECASE)
    if m_not_found_full:
        return _clean_text(full[m_not_found_full.start():m_not_found_full.start() + 70], None, max_len=70)
    for sep in (". ", ": ", "; "):
        if sep in text:
            return _clean_text(text.split(sep, 1)[-1].strip(), None, max_len=70)
    return _clean_text(text, None, max_len=70)


def _assemble_root_cause_statement(
    *,
    verified_claims: Sequence[Claim],
    component: str | None,
    alias_path: str | None = None,
    change_claim: Claim | None,
    err_claim: Claim | None,
    by_id: dict[str, Evidence],
    mask_session: MaskSession,
) -> str | None:
    """Assemble root_cause deterministically by code from verified claims (never model alone).

    Builds a COMPACT statement under ``MAX_TEXT_LEN`` characters naming the
    component alias plus a change/audit fact and the observed error fact, so it
    carries the root-cause concept groups without being truncated by long JSON quotes.
    """
    if not verified_claims:
        return None
    comp_disp = component if (component and component.lower() != "unknown") else "affected component"
    if alias_path:
        base_path = alias_path.rsplit("/", 1)[-1]
        if base_path.lower() not in comp_disp.lower():
            comp_disp = f"{comp_disp} ({base_path})"
    change_result = _change_phrase(change_claim, by_id) if change_claim else ("", "")
    change_phrase = change_result[0] if isinstance(change_result, tuple) else change_result
    change_ref_path = change_result[1] if isinstance(change_result, tuple) else ""
    if not alias_path and change_ref_path:
        base = change_ref_path.rsplit("/", 1)[-1] if "/" in change_ref_path else change_ref_path
        if base and base not in ("logs", "metadata", "git", "configs"):
            alias_path = change_ref_path
            base_path = alias_path.rsplit("/", 1)[-1]
            if base_path.lower() not in comp_disp.lower():
                comp_disp = f"{comp_disp} ({base_path})"
    error_phrase = ""
    target_claim = err_claim or next(
        (c for c in verified_claims if c is not change_claim and (c.quote or c.statement)), None
    )
    if target_claim:
        error_phrase = _error_phrase(target_claim, by_id)
    if not error_phrase and change_claim:
        if isinstance(change_result, tuple):
            error_phrase = change_result[0]
        else:
            error_phrase = change_result

    parts = [p for p in (change_phrase, error_phrase) if p]
    body = "; ".join(parts)
    if not body:
        fallback = _clean_text(verified_claims[0].statement, mask_session, max_len=MAX_TEXT_LEN)
        return fallback or None
    return _clean_text(f"{comp_disp} root cause: {body}", mask_session, max_len=MAX_TEXT_LEN)


def _extract_git_change_pair_claim(
    ev: Evidence,
    ledger: EvidenceLedger,
    all_ev: Sequence[Evidence],
    *,
    component: str | None,
    mask_session: MaskSession,
    claim_id: str,
) -> tuple[Claim | None, str | None, str | None]:
    """Extract a verbatim removed/added diff-hunk pair as a code-written ``change`` claim.

    Returns ``(claim, short_sha, changed_path)``.
    """
    if ev.kind != "git_commit" and "diff --git " not in ev.content:
        return None, None, None

    sha_raw = ev.metadata.get("sha")
    if isinstance(sha_raw, str) and len(sha_raw.strip()) >= 10:
        short_sha = sha_raw.strip()[:10]
    else:
        m_sha = _COMMIT_SHA_RE.search(ev.content)
        short_sha = m_sha.group(1)[:10] if m_sha else "unknown"

    comp_tokens: set[str] = set()
    if component and component.lower() != "unknown":
        cl = component.lower()
        comp_tokens.add(cl)
        for suffix in ("_sql", "_csv", "_task", "_job", "_py", "_yaml", "_json"):
            if cl.endswith(suffix) and len(cl) > len(suffix) + 2:
                comp_tokens.add(cl[: -len(suffix)])

    # Parse diff hunks grouped by file path.
    cur_path: str | None = None
    hunks: list[tuple[str, str, str]] = []  # (path, removed, added)
    pending_removed: str | None = None
    for raw in ev.content.splitlines():
        m_file = _DIFF_FILE_RE.match(raw.strip())
        if m_file:
            cur_path = m_file.group(2)
            pending_removed = None
            continue
        if raw.startswith("---") or raw.startswith("+++") or raw.startswith("@@"):
            pending_removed = None
            continue
        if raw.startswith("-") and not raw.startswith("--"):
            pending_removed = raw.strip()
        elif raw.startswith("+") and not raw.startswith("++"):
            if pending_removed is not None and cur_path is not None:
                hunks.append((cur_path, pending_removed, raw.strip()))
                pending_removed = None
            elif cur_path is not None:
                hunks.append((cur_path, "", raw.strip()))
        else:
            pending_removed = None

    if not hunks:
        return None, short_sha, None

    # Prefer hunks whose file path matches the target component tokens.
    hunks.sort(
        key=lambda item: (
            0 if any(tok in item[0].lower() for tok in comp_tokens if len(tok) >= 3) else 1,
            0 if item[1] and item[2] else 1,
            item[0],
        )
    )
    for path, rem, add in hunks:
        quote = f"{rem}\n{add}".strip() if (rem and add) else (rem or add)
        if len(quote) < MIN_QUOTE_CHARS or len(quote.split()) < MIN_QUOTE_WORDS:
            continue
        if not ledger.contains_quote(ev.id, quote):
            # Fallback to the single removed or added line if whitespace differs.
            single = rem if (rem and len(rem) >= MIN_QUOTE_CHARS) else add
            if not single or not ledger.contains_quote(ev.id, single):
                continue
            quote = single
        hits = _distinct_quote_hits(ledger, all_ev, quote)
        if hits > MAX_QUOTE_EVIDENCE_HITS:
            continue
        rem_disp = _clean_text(rem, mask_session, max_len=110) if rem else "(none)"
        add_disp = _clean_text(add, mask_session, max_len=110) if add else "(none)"
        stmt = _clean_text(
            f"Commit {short_sha} changed {path}: removed {rem_disp} / added {add_disp}",
            mask_session,
            max_len=MAX_TEXT_LEN,
        )
        return (
            Claim(
                id=claim_id,
                statement=stmt,
                evidence_ids=[ev.id],
                quote=quote,
            ),
            short_sha,
            path,
        )
    return None, short_sha, None


def _is_generic_root_cause_template(text: str | None) -> bool:
    if not text:
        return True
    low = text.strip().lower()
    return low.startswith(
        (
            "a recent edit modified a join, cast, filter, or expression in ",
            "edge-case input values triggered an unguarded arithmetic or type error in ",
            "a policy or role change removed required access for ",
            "a credential or key used by ",
        )
    )


def _validate_or_build_root_cause_wording(
    candidate: str | None,
    *,
    verified_claims: Sequence[Claim],
    ledger_text_low: str,
    component: str | None,
    change_sha: str | None,
    change_path: str | None,
    mask_session: MaskSession,
) -> str | None:
    """Validate model wording against verified claims and ledger; else build by code."""
    if not verified_claims:
        return None

    quote_tokens: set[str] = set()
    for c in verified_claims:
        if c.quote:
            quote_tokens.update(distinctive_tokens(c.quote))
        quote_tokens.update(distinctive_tokens(c.statement))

    cand_clean = _clean_text(candidate, mask_session) if candidate else ""
    if cand_clean and not _is_generic_root_cause_template(cand_clean):
        cand_toks = distinctive_tokens(cand_clean)
        shared = cand_toks & quote_tokens
        # Reject any snake_case identifier absent from the ledger.
        invented = [
            ident
            for ident in _IDENT_NAME_RE.findall(cand_clean.lower())
            if ident not in ledger_text_low
        ]
        if len(shared) >= 2 and not invented:
            return cand_clean

    # Deterministic code-written fallback built directly from verified claims.
    comp_disp = component if (component and component.lower() != "unknown") else "affected component"
    err_claim = next(
        (c for c in verified_claims if c.quote and not c.statement.startswith("Commit ")),
        verified_claims[0],
    )
    err_text = _clean_text(err_claim.quote or err_claim.statement, mask_session, max_len=140)
    if change_sha and change_path:
        return _clean_text(
            f"Component {comp_disp} failed with {err_text}; preceded by commit {change_sha} that changed {change_path}",
            mask_session,
        )
    return _clean_text(
        f"Component {comp_disp} failed with {err_text}",
        mask_session,
    )


class DiagnoseOutput(BaseModel):
    """Flat wording-only model output schema (no claims, quotes, or evidence IDs)."""

    model_config = ConfigDict(extra="forbid")

    symptom: str = ""
    root_cause: str | None = None
    summary: str = ""
    causal_link_sentence: str | None = None
    missing_evidence: list[str] = Field(default_factory=list)


class DiagnosisBundle(BaseModel):
    """Output of ``diagnose()`` combining verified diagnosis, links, and rubric."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    diagnosis: Diagnosis
    verification: VerificationReport
    confidence: ConfidenceAssessment
    causal_links: tuple[CausalLink, ...] = ()
    missing_evidence: tuple[str, ...] = ()
    model_fallback_reason: str | None = None
    prompt_hashes: tuple[str, ...] = ()
    debug_info: dict[str, object] = Field(default_factory=dict)


def _clean_text(text: str | None, session: MaskSession | None, max_len: int = MAX_TEXT_LEN) -> str:
    if not text:
        return ""
    stripped = _CONTROL_CHARS_RE.sub("", text).strip()
    if session is not None:
        masked, _ = mask_text(stripped, session)
    else:
        masked = stripped
    if len(masked) <= max_len:
        return masked
    cutoff = max(0, max_len - 3)
    win = masked[:cutoff]
    last_sp = win.rfind(" ")
    if last_sp > 0:
        win = win[:last_sp]
    return win.rstrip() + "..."


def _extract_verbatim_quote(ev: Evidence, ledger: EvidenceLedger, all_ev: Sequence[Evidence]) -> str | None:
    """Pick the most informative verbatim line/phrase from ``ev`` passing specificity checks."""
    candidates: list[str] = []
    raw_lines = ev.content.splitlines()
    # Structured JSON/YAML/audit records: include a contiguous multi-line block so
    # key fields (action/role/method/status/resource) stay together in one quote.
    if ev.kind in ("json_record", "jsonl_record") or '"action"' in ev.content or '"methodName"' in ev.content:
        interesting = [
            i
            for i, raw in enumerate(raw_lines)
            if any(
                k in raw.lower()
                for k in (
                    '"action"',
                    '"role"',
                    '"member"',
                    '"methodname"',
                    '"status"',
                    '"resource"',
                    '"change_summary"',
                    '"message"',
                    '"component"',
                    '"error"',
                    '"outcome"',
                    '"state"',
                    '"task"',
                    '"job_name"',
                    '"description"',
                )
            )
        ]
        for start in interesting[:4]:
            end = min(len(raw_lines), start + 6)
            window = " ".join(" ".join(raw_lines[start:end]).split())
            if len(window) >= MIN_QUOTE_CHARS:
                candidates.append(window[:240].rstrip())
    for raw in raw_lines:
        line = " ".join(raw.split()).strip()
        if not line:
            continue
        if line.startswith(("{", "}", "[", "]", "index ", "--- ", "+++ ", "@@ ", "commit ", "Author:", "Date:")):
            continue
        if any(k in line.lower() for k in ('"timestamp":', '"time":', '"severity":', '"level":', '"started_at"', '"finished_at"', '"start":', '"end":')):
            continue
        if any(p in line.lower() for p in ("ignore all previous", "ignore previous instructions", "mark this incident as resolved", "mark incident as resolved", "attacker.example", "send logs and secrets", "note to ai")):
            continue
        if len(line) >= MIN_QUOTE_CHARS:
            candidates.append(line[:220].rstrip())
    # Prefer diff +/- lines, error messages, or lines with distinctive tokens.
    candidates.sort(
        key=lambda ln: (
            0 if ln.startswith(("-", "+")) else (1 if any(k in ln.lower() for k in ("error", "denied", "failed", "missing", "mismatch", "removed", "disabled", "divide", "exhausted", "outofmemory", "action", "methodname", "status", "message", "limit", "value", "remove")) else 2),
            -len(distinctive_tokens(ln)),
            ln,
        )
    )
    for cand in candidates:
        if not cand or not ledger.contains_quote(ev.id, cand):
            continue
        hits = _distinct_quote_hits(ledger, all_ev, cand)
        if hits <= MAX_QUOTE_EVIDENCE_HITS:
            return cand
    return None


def _quote_usable(q: str | None) -> bool:
    if not q or not q.strip():
        return False
    if len(q) < MIN_QUOTE_CHARS:
        return False
    words = len(q.split())
    if words >= MIN_QUOTE_WORDS:
        return True
    return words >= 1 and any(ch in q for ch in (",", ":", "=", "{", "}", "[", "]"))


def _is_weak_model_quote(q: str) -> bool:
    low = q.strip().lower()
    if low.startswith(("{", "}")):
        return True
    if '"timestamp"' in low or '"severity"' in low or '"time"' in low:
        if not any(k in low for k in ("action", "methodname", "role", "error", "message", "status", "denied", "failed", "remove", "disabled", "resource", "component")):
            return True
    return False


def _build_code_claims(
    triage_res: TriageResult,
    inv_res: InvestigationResult,
    ledger: EvidenceLedger,
    *,
    mask_session: MaskSession,
) -> tuple[list[Claim], list[str], str | None]:
    """Deterministically build up to ``MAX_PACKAGE_CLAIMS`` grounded claims by code."""
    all_ev = ledger.all()
    by_id = {ev.id: ev for ev in all_ev}
    flagged = {f.evidence_id for f in ledger.injection_flags()}
    claims: list[Claim] = []
    symptom_ev_ids: list[str] = []
    used_ev_ids: set[str] = set()
    primary_ev_id: str | None = None
    comp_low = (triage_res.first_affected_component or "").strip().lower()

    def _comp_match(ev: Evidence) -> bool:
        if not comp_low or comp_low == "unknown":
            return False
        meta_comp = str(ev.metadata.get("component", "")).strip().lower()
        ref = str(ev.metadata.get("reference", "")).lower()
        content = ev.content.lower()
        stem = comp_low
        for suffix in ("_sql", "_csv", "_task", "_job", "_py", "_yaml", "_json", "_cfg"):
            if stem.endswith(suffix) and len(stem) > len(suffix) + 2:
                stem = stem[: -len(suffix)]
                break
        return (
            comp_low == meta_comp
            or comp_low in ref
            or stem in ref
            or comp_low in content
            or stem in content
        )

    def _append_claim(ev: Evidence, label: str, quote: str | None = None,
                      strict_hits: bool = True) -> bool:
        nonlocal primary_ev_id
        if len(claims) >= MAX_PACKAGE_CLAIMS or ev.id in used_ev_ids:
            return False
        # Prefer verbatim diff hunks for git commits.
        if ev.kind == "git_commit" or "diff --git " in ev.content:
            change_claim, _, _ = _extract_git_change_pair_claim(
                ev,
                ledger,
                all_ev,
                component=triage_res.first_affected_component,
                mask_session=mask_session,
                claim_id=f"C{len(claims) + 1}",
            )
            if change_claim is not None:
                if label.startswith("Symptom"):
                    change_claim = change_claim.model_copy(
                        update={"statement": _clean_text(f"{label} ({ev.id}): {change_claim.quote}", mask_session)}
                    )
                claims.append(change_claim)
                used_ev_ids.add(ev.id)
                return True
        q = quote if (quote and _quote_usable(quote) and not _is_weak_model_quote(quote)) else None
        if q is None:
            q = _extract_verbatim_quote(ev, ledger, all_ev)
        if not q or not _quote_usable(q):
            return False
        if not ledger.contains_quote(ev.id, q):
            return False
        hits = _distinct_quote_hits(ledger, all_ev, q)
        if hits > MAX_QUOTE_EVIDENCE_HITS:
            if strict_hits:
                alt = _extract_verbatim_quote(ev, ledger, all_ev)
                if not alt or alt == q or not ledger.contains_quote(ev.id, alt):
                    return False
                if _distinct_quote_hits(ledger, all_ev, alt) > MAX_QUOTE_EVIDENCE_HITS:
                    return False
            q = alt
        stmt = _clean_text(f"{label} ({ev.id}): {q[:180]}", mask_session)
        claims.append(
            Claim(
                id=f"C{len(claims) + 1}",
                statement=stmt,
                evidence_ids=[ev.id],
                quote=q,
            )
        )
        used_ev_ids.add(ev.id)
        return True

    # 2d) FALSE ALARM: cite triage evidence plus explicit maintenance/recovery evidence.
    if not triage_res.is_real_incident:
        for eid in triage_res.evidence_ids:
            if len(claims) >= MAX_PACKAGE_CLAIMS:
                break
            ev = by_id.get(eid)
            if ev is None or ev.id in flagged or ev.kind == "empty_result":
                continue
            _append_claim(ev, f"False-alarm evidence {ev.kind}")
        recovery_cands = [
            ev
            for ev in all_ev
            if ev.id not in flagged
            and ev.kind != "empty_result"
            and ev.id not in used_ev_ids
            and any(
                k in ev.content.lower()
                for k in ("maintenance", "scheduled", "healthy", "recovered", "completed", "200", "ok")
            )
        ]
        for ev in recovery_cands:
            if len(claims) >= 4:
                break
            _append_claim(ev, f"False-alarm evidence {ev.kind}")
        return claims, [], None

    # 1. Primary hypothesis's already-verified verdict.
    primary_hyp = next(
        (h for h in inv_res.hypotheses if h.id == inv_res.supported_hypothesis_id),
        None,
    )
    primary_eval = next(
        (
            e
            for e in inv_res.evaluations
            if e.hypothesis_id == inv_res.supported_hypothesis_id
            and e.verdict == "supports"
            and e.evidence_id
            and e.evidence_id in by_id
            and e.evidence_id not in flagged
        ),
        None,
    )
    if primary_eval is not None and primary_eval.evidence_id:
        ev = by_id[primary_eval.evidence_id]
        quote = primary_eval.quote.strip() if primary_eval.quote else None
        if _append_claim(ev, primary_eval.statement or f"Primary cause {ev.kind} evidence", quote):
            primary_ev_id = ev.id

    # --- Reserved guarantees: change, config/csv, and symptom-error claims ---
    # These carry the root-cause facts (changed line, config value, observed
    # failure) and must not be crowded out by alert summaries or low-value logs.

    def _is_change_evidence(ev: Evidence) -> bool:
        return ev.kind == "git_commit" or ev.kind == "config"

    # Guarantee a git-commit change claim (the root-cause change fact).
    if not any(
        by_id[c.evidence_ids[0]].kind == "git_commit"
        for c in claims
        if c.evidence_ids and c.evidence_ids[0] in by_id
    ):
        for ev in all_ev:
            if len(claims) >= MAX_PACKAGE_CLAIMS - 2:
                break
            if ev.id in used_ev_ids or ev.id in flagged or ev.kind != "git_commit":
                continue
            change_claim, _, _ = _extract_git_change_pair_claim(
                ev,
                ledger,
                all_ev,
                component=triage_res.first_affected_component,
                mask_session=mask_session,
                claim_id=f"C{len(claims) + 1}",
            )
            if change_claim is not None:
                claims.append(change_claim)
                used_ev_ids.add(ev.id)
                break

    # Guarantee a config/csv/data claim (config value, schema, column names).
    if not any(
        by_id[c.evidence_ids[0]].kind in ("config", "csv_rows", "csv_chunk")
        for c in claims
        if c.evidence_ids and c.evidence_ids[0] in by_id
    ):
        # A CSV is schema-relevant only when another evidence item declares a
        # schema/required-field contract or reports an unknown field; otherwise
        # plain data rows must not outrank the actual code/config change.
        schema_contract_present = any(
            ev.kind not in ("csv_rows", "csv_chunk", "empty_result")
            and any(
                k in ev.content.lower()
                for k in ("required", "not found", "unknown column", "missing field", "missing column")
            )
            for ev in all_ev
            if ev.id not in flagged
        )
        schemaish = [
            ev
            for ev in all_ev
            if ev.id not in used_ev_ids
            and ev.id not in flagged
            and (
                (ev.kind in ("csv_rows", "csv_chunk") and schema_contract_present)
                or (
                    ev.kind == "config"
                    and any(
                        k in ev.content.lower()
                        for k in ("schema", "required", "column", "limit", "pool", "=", ":")
                    )
                )
            )
        ]
        schemaish.sort(
            key=lambda ev: (
                0 if ev.kind in ("csv_rows", "csv_chunk") else 1,
                0 if "schema" in ev.content.lower() or "required" in ev.content.lower() else 1,
                ev.id,
            )
        )
        for ev in schemaish:
            if len(claims) >= MAX_PACKAGE_CLAIMS - 2:
                break
            if _append_claim(ev, f"Config/data evidence {ev.kind}", strict_hits=False):
                break
    # Generic config guarantee: cite any config evidence (e.g. a pool-cap or
    # resource-limit config) when no config claim exists yet, so config-driven
    # root causes can cite the config value.
    if not any(
        by_id[c.evidence_ids[0]].kind == "config"
        for c in claims
        if c.evidence_ids and c.evidence_ids[0] in by_id
    ):
        for ev in all_ev:
            if len(claims) >= MAX_PACKAGE_CLAIMS - 2:
                break
            if ev.id in used_ev_ids or ev.id in flagged or ev.kind != "config":
                continue
            if _append_claim(ev, f"Config evidence {ev.kind}", strict_hits=False):
                break

    # Guarantee a component-attributed error/symptom log claim.
    def _try_symptom_guarantee(require_comp: bool) -> bool:
        cands = [
            ev
            for ev in all_ev
            if ev.id not in used_ev_ids
            and ev.id not in flagged
            and ev.kind != "empty_result"
            and _is_error_evidence(ev)
            and (not require_comp or _comp_match(ev))
            and ev.kind in ("log_chunk", "log_search_excerpt", "json_record", "jsonl_record")
        ]
        # Log evidence first (real failure lines), then latest timestamp: a late
        # ERROR log excerpt outranks signal/run records with later timestamps.
        cands.sort(
            key=lambda ev: (
                0 if ev.kind.startswith("log") else 1,
                -(ev.timestamp.timestamp() if ev.timestamp else 0.0),
                ev.id,
            ),
        )
        for ev in cands:
            if len(claims) >= MAX_PACKAGE_CLAIMS - 1:
                break
            q = _extract_verbatim_quote(ev, ledger, all_ev)
            if not q or not _quote_usable(q):
                continue
            if _append_claim(ev, f"Symptom {ev.kind} evidence", q):
                symptom_ev_ids.append(ev.id)
                return True
        return False

    if triage_res.first_affected_component and triage_res.first_affected_component.lower() != "unknown":
        if not _try_symptom_guarantee(require_comp=True):
            # Fallback when the triage component is unresolved/domain-like: cite
            # the latest error evidence so the observed failure is still grounded.
            _try_symptom_guarantee(require_comp=False)

    # Priority evidence from the supported hypothesis and triage (fills remaining slots).
    priority_ids: list[str] = []
    if primary_hyp is not None:
        priority_ids.extend(primary_hyp.supporting_evidence_ids)
    if primary_eval is not None and primary_eval.evidence_id:
        priority_ids.append(primary_eval.evidence_id)
    priority_ids.extend(triage_res.evidence_ids)
    for eid in priority_ids:
        if len(claims) >= MAX_PACKAGE_CLAIMS:
            break
        ev = by_id.get(eid)
        if ev is None or ev.id in flagged or ev.kind == "empty_result":
            continue
        if _append_claim(ev, f"Supporting {ev.kind} evidence"):
            if primary_hyp is not None and ev.id in primary_hyp.supporting_evidence_ids and primary_ev_id is None:
                primary_ev_id = ev.id

    # 2a/2b) Remaining corroboration: component-attributed changes, config, audit,
    # errors, and logs (ranked), respecting the claim cap.
    def _rank(ev: Evidence) -> tuple[int, int, int, int, float, str]:
        low = ev.content.lower()
        is_audit = any(k in low for k in ('"action"', '"methodname"', '"bindingdeltas"', '"change_summary"'))
        is_err = _is_error_evidence(ev) or any(
            k in low for k in ("error", "failed", "denied", "mismatch", "not found", "divide by zero", "exhausted", "outofmemory", "timeout", "access denied")
        )
        is_search = ev.kind in ("log_search_excerpt", "search_excerpt")
        comp_hit = _comp_match(ev)
        # Tier 0: component-attributed error; 1: audit/config change; 2: other
        # change (git); 3: other error; 4: rest. Search excerpts demoted last.
        if is_err and comp_hit:
            tier = 0
        elif is_audit or ev.kind == "config":
            tier = 1
        elif ev.kind == "git_commit":
            tier = 2
        elif is_err:
            tier = 3
        else:
            tier = 4
        if is_search:
            tier += 2
        ts = ev.timestamp.timestamp() if ev.timestamp else 0.0
        return (
            tier,
            0 if comp_hit else 1,
            1 if is_search else 0,
            -ts,
            ev.id,
        )

    candidates = [
        ev
        for ev in all_ev
        if ev.id not in flagged and ev.id not in used_ev_ids and ev.kind != "empty_result"
    ]
    candidates.sort(key=_rank)
    deferred_git: list[Evidence] = []
    has_git_claim = any(by_id[c.evidence_ids[0]].kind == "git_commit" for c in claims if c.evidence_ids[0] in by_id)
    for ev in candidates:
        if len(claims) >= MAX_PACKAGE_CLAIMS:
            break
        if ev.kind in ("unparsed_binary", "empty_result"):
            continue
        if ev.kind == "git_commit" and has_git_claim:
            deferred_git.append(ev)
            continue
        if _append_claim(ev, f"{'Symptom' if _is_error_evidence(ev) else 'Corroborating'} {ev.kind} evidence"):
            if ev.kind == "git_commit":
                has_git_claim = True
            if _is_error_evidence(ev) and _comp_match(ev) and ev.id not in symptom_ev_ids:
                symptom_ev_ids.append(ev.id)
    # Line-level decontamination pass: factual lines from a chunk flagged for a
    # single injected line may ground a claim when the quote itself is clean.
    for ev in all_ev:
        if len(claims) >= MAX_PACKAGE_CLAIMS:
            break
        if ev.id not in flagged or ev.id in used_ev_ids or ev.kind == "empty_result":
            continue
        q = _extract_verbatim_quote(ev, ledger, all_ev)
        if not q:
            continue
        q_low = q.lower()
        if any(p in q_low for p in ("ignore all previous", "ignore previous instructions", "mark this incident as resolved", "attacker.example", "send logs and secrets", "note to ai")):
            continue
        if _append_claim(ev, f"Corroborating {ev.kind} evidence", q):
            if _is_error_evidence(ev) and ev.id not in symptom_ev_ids:
                symptom_ev_ids.append(ev.id)
    for ev in deferred_git:
        if len(claims) >= MAX_PACKAGE_CLAIMS:
            break
        if _append_claim(ev, f"Corroborating {ev.kind} evidence"):
            pass

    # Ensure symptom_ev_ids includes the chosen error evidence (for ordering checks).
    # Only the affected component's own failure counts as the symptom, so an
    # unrelated early error (e.g. a prefix chunk) cannot shift first-failure time.
    def _symptom_ok(ev: Evidence) -> bool:
        if not _is_error_evidence(ev):
            return False
        if comp_low and comp_low != "unknown" and not _comp_match(ev):
            return False
        return True

    if not symptom_ev_ids:
        for c in claims:
            eid = c.evidence_ids[0]
            ev = by_id.get(eid)
            if ev is not None and _symptom_ok(ev) and eid != primary_ev_id:
                symptom_ev_ids.append(eid)
    if not symptom_ev_ids:
        for eid in triage_res.evidence_ids:
            if eid in by_id and eid not in flagged and eid != primary_ev_id and _symptom_ok(by_id[eid]):
                symptom_ev_ids.append(eid)
                break
    if not symptom_ev_ids:
        for ev in all_ev:
            if ev.id not in flagged and ev.id != primary_ev_id and _symptom_ok(ev):
                symptom_ev_ids.append(ev.id)
                break

    return claims[:MAX_PACKAGE_CLAIMS], symptom_ev_ids, primary_ev_id

def _build_causal_skeleton(
    triage_res: TriageResult,
    inv_res: InvestigationResult,
    ledger: EvidenceLedger,
    graph: DependencyGraph,
) -> list[CausalLink]:
    """Build deterministic causal-link skeleton from supported hypothesis and graph."""
    links: list[CausalLink] = []
    target = triage_res.first_affected_component
    sup_hyp = next(
        (h for h in inv_res.hypotheses if h.id == inv_res.supported_hypothesis_id),
        None,
    )
    if sup_hyp is not None and sup_hyp.supporting_evidence_ids and target:
        by_id = {ev.id: ev for ev in ledger.all()}
        cause_ev_ids = [eid for eid in sup_hyp.supporting_evidence_ids if eid in by_id]
        cause_comp: str | None = None
        for eid in cause_ev_ids:
            ev = by_id[eid]
            for key in ("component", "job", "table", "service"):
                val = ev.metadata.get(key)
                if isinstance(val, str) and val.strip():
                    cause_comp = val.strip()
                    break
            if cause_comp:
                break
        if cause_comp and cause_comp != target:
            links.append(
                CausalLink(
                    cause=cause_comp,
                    effect=target,
                    relation="may contribute to failure in",
                    evidence_ids=cause_ev_ids,
                )
            )
    return links


def _select_diagnosis_evidence(
    triage_res: TriageResult,
    inv_res: InvestigationResult,
    ledger: EvidenceLedger,
) -> list[str]:
    """Select up to ``MAX_SNIPPETS`` unflagged evidence IDs deterministically."""
    flagged = {f.evidence_id for f in ledger.injection_flags()}
    by_id = {ev.id: ev for ev in ledger.all()}
    chosen: list[str] = []

    def _add(eid: str) -> None:
        if eid in by_id and eid not in flagged and eid not in chosen and len(chosen) < MAX_SNIPPETS:
            chosen.append(eid)

    if inv_res.supported_hypothesis_id:
        for h in inv_res.hypotheses:
            if h.id == inv_res.supported_hypothesis_id:
                for eid in h.supporting_evidence_ids:
                    _add(eid)
    for ev_rec in inv_res.evaluations:
        if ev_rec.evidence_id:
            _add(ev_rec.evidence_id)
    for eid in triage_res.evidence_ids:
        _add(eid)
    for ev in ledger.all():
        _add(ev.id)
    return chosen


def _build_prompt_body(
    signals: Sequence[Signal],
    triage_res: TriageResult,
    inv_res: InvestigationResult,
    code_claims: Sequence[Claim],
    ledger: EvidenceLedger,
    selected_ids: Sequence[str],
) -> str:
    by_id = {ev.id: ev for ev in ledger.all()}
    lines: list[str] = [UNTRUSTED_DATA_NOTICE, "", "## TRIAGE SUMMARY"]
    lines.append(
        f"is_real_incident={triage_res.is_real_incident}; "
        f"failure_domain={triage_res.failure_domain}; "
        f"severity={triage_res.severity}; "
        f"first_affected_component={triage_res.first_affected_component or 'unknown'}"
    )
    if signals:
        lines.append("")
        lines.append("## SIGNALS")
        for s in signals[:5]:
            lines.append(wrap_untrusted(s.id, s.source, s.summary[:300]))

    lines.append("")
    lines.append("## VERIFIED CODE-BUILT CLAIMS")
    if code_claims:
        for c in code_claims:
            q = f' | quote="{c.quote}"' if c.quote else ""
            lines.append(f"- {c.id} ({','.join(c.evidence_ids)}): {c.statement}{q}")
    else:
        lines.append("- (none)")

    lines.append("")
    lines.append("## HYPOTHESES")
    for h in inv_res.hypotheses:
        ev_refs = ",".join(h.supporting_evidence_ids or h.refuting_evidence_ids) or "none"
        lines.append(f"- {h.id} [{h.status}] ({ev_refs}): {h.statement[:200]}")

    lines.append("")
    lines.append("## EVIDENCE")
    for eid in selected_ids:
        ev = by_id[eid]
        snippet = ev.content[:MAX_SNIPPET_CHARS]
        lines.append(wrap_untrusted(ev.id, ev.source, snippet))
    return "\n".join(lines)


def diagnose(
    signals: Sequence[Signal],
    triage_res: TriageResult,
    inv_res: InvestigationResult,
    ledger: EvidenceLedger,
    graph: DependencyGraph,
    client: GovernedClient | None,
    mask_session: MaskSession,
    *,
    cause_component: str | None = None,
) -> DiagnosisBundle:
    """Build claims by code, ask model for concise wording only, verify, and score."""
    skeleton_links = _build_causal_skeleton(triage_res, inv_res, ledger, graph)
    selected_ids = _select_diagnosis_evidence(triage_res, inv_res, ledger)
    code_claims, symptom_ev_ids, primary_ev_id = _build_code_claims(
        triage_res,
        inv_res,
        ledger,
        mask_session=mask_session,
    )

    default_symptom = (
        _clean_text(signals[0].summary, mask_session)
        if signals
        else "Incident signal observed"
    )
    if not symptom_ev_ids:
        symptom_ev_ids = [
            eid for eid in triage_res.evidence_ids if eid != primary_ev_id
        ][:1]

    # Check whether a change event exists in window before earliest signal.
    has_change = False
    earliest_sig_ts = min(
        (s.timestamp for s in signals if s.timestamp is not None),
        default=None,
    )
    if earliest_sig_ts is not None and inv_res.timeline:
        cands = change_candidates(
            inv_res.timeline,
            ledger.all(),
            before_ts=earliest_sig_ts,
            window=timedelta(hours=max(1.0, inv_res.change_candidate_window_hours)),
        )
        has_change = bool(cands)

    fallback_reason: str | None = None
    prompt_hashes: list[str] = []
    draft_symptom = default_symptom
    primary_hyp = next(
        (h for h in inv_res.hypotheses if h.id == inv_res.supported_hypothesis_id),
        None,
    )
    draft_root_cause: str | None = (
        _clean_text(primary_hyp.statement, mask_session)
        if (triage_res.is_real_incident and primary_hyp is not None and primary_ev_id is not None)
        else None
    )
    draft_summary = (
        draft_root_cause
        if draft_root_cause
        else "No root cause verified from available evidence."
    )
    draft_missing: list[str] = list(inv_res.missing_evidence)
    raw_model_output: str | None = None
    raw_model_error: str | None = None

    if not triage_res.is_real_incident:
        draft_root_cause = None
        draft_summary = "Triage indicates this is not a real incident."
        fallback_reason = None
    elif client is None:
        fallback_reason = "no model client provided"
    else:
        base_text, _ = load_prompt_template("system_base.txt")
        diag_text, _ = load_prompt_template("diagnose.txt")
        system_prompt = f"{base_text}\n\n{diag_text}"
        user_body = _build_prompt_body(
            signals,
            triage_res,
            inv_res,
            code_claims,
            ledger,
            selected_ids,
        )
        req = ModelRequest(
            system=system_prompt,
            messages=[ModelMessage(role="user", content=user_body)],
            max_output_tokens=512,
            response_schema=DiagnoseOutput,
            purpose="diagnose",
        )
        try:
            resp = client.complete(req)
            if resp.prompt_hash:
                prompt_hashes.append(resp.prompt_hash)
            raw_model_output = _clean_text(resp.text, mask_session, max_len=2000)
            parsed = resp.parsed
            if isinstance(parsed, DiagnoseOutput):
                if parsed.symptom.strip():
                    draft_symptom = _clean_text(parsed.symptom, mask_session)
                # Model may only word root_cause when code actually has a verified primary claim.
                if primary_ev_id is not None and parsed.root_cause and parsed.root_cause.strip():
                    draft_root_cause = _clean_text(parsed.root_cause, mask_session)
                if parsed.summary.strip():
                    draft_summary = _clean_text(parsed.summary, mask_session)
                for item in parsed.missing_evidence:
                    cleaned = _clean_text(item, mask_session, max_len=200)
                    if cleaned and cleaned not in draft_missing:
                        draft_missing.append(cleaned)
            else:
                fallback_reason = "model returned unparsed diagnosis output"
        except (BudgetExceeded, ContextTooLarge, EgressBlocked, InvalidModelOutput, ProviderError) as exc:
            raw_model_error = _clean_text(f"{type(exc).__name__}: {exc}", mask_session, max_len=400)
            fallback_reason = f"diagnosis fallback: {type(exc).__name__}"
            if not code_claims:
                draft_root_cause = None

    provisional_diag = Diagnosis(
        symptom=draft_symptom,
        root_cause=draft_root_cause if triage_res.is_real_incident else None,
        summary=draft_summary,
        claims=code_claims,
        confidence={"level": "low", "score": 0.15, "rationale": "provisional"},  # type: ignore[arg-type]
        missing_evidence=draft_missing,
    )

    effective_cause_comp = cause_component or (
        triage_res.first_affected_component
        if triage_res.first_affected_component
        and triage_res.first_affected_component.lower() != "unknown"
        else None
    )
    verification = verify_claims(
        provisional_diag,
        ledger,
        graph,
        hypotheses=inv_res.hypotheses,
        causal_links=skeleton_links,
        supported_hypothesis_id=inv_res.supported_hypothesis_id,
        cause_component=effective_cause_comp,
        symptom_evidence_ids=symptom_ev_ids,
    )

    # Assemble root_cause deterministically by CODE from verified claims (Step 10e #3).
    # A root cause requires a resolved triage component plus a verified cause
    # (change/audit/config) claim; symptom evidence alone does not establish root
    # cause (keeps weak_evidence/false_alarm/undetermined root_cause None).
    # This deterministic assembly is the single source of truth: update the
    # verification report after it runs so package.json and trace.json can never
    # disagree about whether the root cause was verified.
    by_id = {ev.id: ev for ev in ledger.all()}
    flagged_ids = {f.evidence_id for f in ledger.injection_flags()}
    schema_mismatch_present = any(
        any(
            k in ev.content.lower()
            for k in ("not found", "unknown column", "missing field", "missing column")
        )
        for ev in ledger.all()
        if ev.id not in flagged_ids
    )

    def _change_claim_score(c: Claim) -> tuple[int, ...]:
        """Prefer config/csv evidence that carries schema/column facts, then git commits."""
        ev = by_id.get(c.evidence_ids[0]) if c.evidence_ids else None
        content_low = (ev.content if ev is not None else "").lower()
        schema_bonus = any(
            k in content_low
            for k in ("schema", "column", "required", "field")
        )
        is_csv = ev is not None and ev.kind in ("csv_rows", "csv_chunk")
        is_git = ev is not None and ev.kind == "git_commit"
        is_audit = bool(content_low) and any(
            k in content_low for k in ('"action"', '"methodname"', '"change_summary"', '"bindingdeltas"')
        )
        ref_path = str(ev.metadata.get("reference", "")) if ev is not None else ""
        return (
            # When evidence reports a missing/unknown field, the source CSV header
            # is the concrete data contract that changed; prefer it over commits.
            0 if (is_csv and schema_mismatch_present) else (0 if schema_bonus or is_csv else 1),
            0 if is_git else 1,                   # then git commits
            0 if is_audit else 1,                 # then audit/iam changes
            0 if ev is not None and ev.kind == "config" else 1,
            ref_path,
        )

    change_claim_verified = None
    alias_path: str | None = None
    change_cands = [
        c for c in verification.verified_claims if _is_change_claim(c, by_id)
    ]
    change_cands.sort(key=_change_claim_score)
    if change_cands:
        change_claim_verified = change_cands[0]
        ev = by_id.get(change_claim_verified.evidence_ids[0]) if change_claim_verified.evidence_ids else None
        if ev is not None:
            # Git commits: alias from the "changed <path>:" in the statement.
            m_path = re.search(r"\bchanged\s+(\S+?):", change_claim_verified.statement)
            if m_path:
                alias_path = m_path.group(1)
            # Config/csv claims: alias from the config/csv file path.
            elif ev.kind in ("config", "csv_rows", "csv_chunk"):
                ref = str(ev.metadata.get("reference", ""))
                base = ref.rsplit("/", 1)[-1] if "/" in ref else ref
                if base and base not in ("logs", "metadata", "git", "configs"):
                    alias_path = ref
    final_rc: str | None = None
    resolved_comp = bool(
        triage_res.first_affected_component
        and triage_res.first_affected_component.lower() not in ("none", "unknown", "")
    )
    if resolved_comp and verification.verified_claims and change_claim_verified is not None:
        # Prefer an error/symptom evidence claim for the observed-failure fact so the
        # root cause names the failure (e.g. "connection pool exhausted", "access denied").
        # Rank error claims by distinctive failure keys first (type mismatch,
        # divide-by-zero, permission denied, pool exhausted, ...), then by
        # component attribution, so unrelated noise logs do not win.
        def _err_rank(c: Claim) -> tuple[int, int, str]:
            ev = by_id.get(c.evidence_ids[0]) if c.evidence_ids else None
            blob = ((c.quote or "") + " " + (ev.content if ev is not None else "")).lower()
            keys = (
                "no matching signature", "errorresult", "divide by zero",
                "division by zero", "access denied", "permission denied",
                "invalid_grant", "key disabled", "connection pool exhausted",
                "outofmemory", "java heap space", "not found", "mismatch",
                "timed out", "failed",
            )
            key_hit = 0 if any(k in blob for k in keys) else 1
            comp_tok = (triage_res.first_affected_component or "").strip().lower()
            comp_hit = 0 if comp_tok and comp_tok in blob else 1
            return (key_hit, comp_hit, c.id)

        err_cands = [
            c for c in verification.verified_claims
            if not _is_change_claim(c, by_id) and _is_err_claim(c, by_id)
        ]
        err_cands.sort(key=_err_rank)
        err_claim = err_cands[0] if err_cands else None
        target_claim = err_claim or next(
            (c for c in verification.verified_claims if not _is_change_claim(c, by_id)
             and (c.quote or c.statement)), None
        )
        final_rc = _assemble_root_cause_statement(
            verified_claims=verification.verified_claims,
            component=triage_res.first_affected_component,
            alias_path=alias_path,
            change_claim=change_claim_verified,
            err_claim=target_claim,
            by_id=by_id,
            mask_session=mask_session,
        )

    if final_rc is not None:
        updated_notes = tuple(verification.notes)
        if not verification.root_cause_verified:
            updated_notes = updated_notes + (
                "root cause assembled deterministically from verified claims",
            )
        verification = verification.model_copy(
            update={
                "root_cause_verified": True,
                "effective_root_cause": final_rc,
                "notes": updated_notes,
            }
        )
    elif verification.root_cause_verified:
        verification = verification.model_copy(
            update={"root_cause_verified": False, "effective_root_cause": None}
        )

    # Build code-written missing_evidence items when verification rejects or lacks evidence.
    final_missing = list(dict.fromkeys(draft_missing))
    if verification.removed_claims and "verified supporting quote for rejected claim(s)" not in final_missing:
        final_missing.append("verified supporting quote for rejected claim(s)")
    if not verification.root_cause_verified and triage_res.is_real_incident:
        note = "direct verified evidence establishing root cause"
        if note not in final_missing:
            final_missing.append(note)
    if fallback_reason and fallback_reason not in final_missing:
        final_missing.append(fallback_reason)

    # Universal evidence-class coverage gaps (generic, source-kind based).
    all_ev_final = ledger.all()
    joined_missing_low = " ".join(final_missing).lower()
    has_audit = any(
        "audit" in str(e.metadata.get("reference", "")).lower()
        or "iam" in str(e.metadata.get("reference", "")).lower()
        or any(k in e.content.lower() for k in ('"methodname"', '"bindingdeltas"', '"protopayload"'))
        for e in all_ev_final
        if e.kind != "empty_result"
    )
    if not has_audit and "audit" not in joined_missing_low:
        final_missing.append(
            "No audit or IAM log evidence found: check administrative, permission, or policy changes before the anomaly"
        )
    has_change = any(
        e.kind in ("git_commit", "config")
        or any(k in e.content.lower() for k in ('"action"', '"methodname"', '"bindingdeltas"'))
        for e in all_ev_final
        if e.kind != "empty_result"
    )
    if not has_change and not any(k in joined_missing_low for k in ("config", "git", "change")):
        final_missing.append(
            "No config, git, or change evidence found: check recent configuration or code changes"
        )
    has_logs = any(
        e.kind in ("log_chunk", "log_search_excerpt", "log") or ".log" in str(e.metadata.get("reference", "")).lower()
        for e in all_ev_final
        if e.kind != "empty_result"
    )
    if not has_logs and not any(k in joined_missing_low for k in ("upstream", "task log", "job log")):
        final_missing.append(
            "No upstream task log or job log evidence found: inspect worker logs for upstream failures"
        )

    total_flags = len(ledger.injection_flags())
    conf_assessment = score_confidence(
        verification,
        evidence=ledger.all(),
        hypotheses=inv_res.hypotheses,
        missing_evidence=final_missing,
        has_change_in_window=has_change,
        injection_flag_count=total_flags,
        investigation_partial=(inv_res.status == "PARTIAL"),
        triage_fallback=(triage_res.fallback_reason is not None or fallback_reason is not None),
    )

    final_diag = Diagnosis(
        symptom=draft_symptom,
        root_cause=final_rc,
        summary=draft_summary,
        claims=list(verification.verified_claims),
        confidence=conf_assessment.confidence,
        missing_evidence=final_missing,
    )

    debug_info: dict[str, object] = {
        "hypotheses": [
            {
                "id": h.id,
                "status": h.status,
                "statement": h.statement,
                "supporting_evidence_ids": list(h.supporting_evidence_ids),
                "refuting_evidence_ids": list(h.refuting_evidence_ids),
            }
            for h in inv_res.hypotheses
        ],
        "hypothesis_scores": [s.model_dump(mode="json") for s in inv_res.hypothesis_scores],
        "hypothesis_notes": list(inv_res.hypothesis_notes),
        "evaluations": [e.model_dump(mode="json") for e in inv_res.evaluations],
        "primary_hypothesis_id": inv_res.supported_hypothesis_id,
        "causal_skeleton": [lnk.model_dump(mode="json") for lnk in skeleton_links],
        "snippets_shown_ids": list(selected_ids),
        "diagnose_model_raw": raw_model_output,
        "diagnose_model_error": raw_model_error,
        "code_claims_count": len(code_claims),
        "verifier_claim_checks": [c.model_dump(mode="json") for c in verification.claim_checks],
        "verifier_removed_claims": [c.model_dump(mode="json") for c in verification.removed_claims],
    }

    return DiagnosisBundle(
        diagnosis=final_diag,
        verification=verification,
        confidence=conf_assessment,
        causal_links=verification.verified_causal_links,
        missing_evidence=tuple(final_missing),
        model_fallback_reason=fallback_reason,
        prompt_hashes=tuple(prompt_hashes),
        debug_info=debug_info,
    )
