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


def _assemble_root_cause_statement(
    *,
    verified_claims: Sequence[Claim],
    component: str | None,
    change_claim: Claim | None,
    mask_session: MaskSession,
) -> str | None:
    """Assemble root_cause deterministically by code from verified claims (never model alone)."""
    if not verified_claims:
        return None
    comp_disp = component if (component and component.lower() != "unknown") else "affected component"

    # Prefer a non-change claim with an error/cause quote for the first half.
    err_claim = next(
        (
            c
            for c in verified_claims
            if c.quote
            and not c.statement.startswith("Commit ")
            and not c.statement.startswith("Bridge ")
            and any(k in (c.quote or "").lower() for k in ("error", "signature", "mismatch", "denied", "403", "missing", "failed", "not found", "exhausted", "oom", "memory"))
        ),
        next(
            (c for c in verified_claims if c.quote and not c.statement.startswith("Commit ")),
            None,
        ),
    )
    cause_claim = change_claim or next(
        (c for c in verified_claims if c.statement.startswith("Commit ") or c.statement.startswith("Bridge ")),
        None,
    )

    err_part = _clean_text((err_claim.quote if err_claim else None) or "", mask_session, max_len=105)
    cause_part = ""
    if cause_claim is not None and cause_claim is not err_claim:
        raw_cause = cause_claim.statement
        if cause_claim.statement.startswith("Commit "):
            # Keep the short SHA + path + diff lines compactly within 300 chars.
            cause_part = _clean_text(raw_cause, mask_session, max_len=165)
        else:
            cause_part = _clean_text(cause_claim.quote or raw_cause, mask_session, max_len=135)

    if err_part and cause_part:
        return _clean_text(
            f"{comp_disp} failed: {err_part}; preceded by {cause_part}",
            mask_session,
            max_len=MAX_TEXT_LEN,
        )
    if err_part:
        return _clean_text(f"{comp_disp} failed: {err_part}", mask_session, max_len=MAX_TEXT_LEN)
    if cause_part:
        return _clean_text(f"{comp_disp} failed; preceded by {cause_part}", mask_session, max_len=MAX_TEXT_LEN)
    return _clean_text(verified_claims[0].statement, mask_session, max_len=MAX_TEXT_LEN)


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
        hits = sum(1 for item in all_ev if ledger.contains_quote(item.id, quote))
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


def _clean_text(text: str | None, session: MaskSession, max_len: int = MAX_TEXT_LEN) -> str:
    if not text:
        return ""
    stripped = _CONTROL_CHARS_RE.sub("", text).strip()
    masked, _ = mask_text(stripped, session)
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
    for raw in ev.content.splitlines():
        line = " ".join(raw.split()).strip()
        if not line:
            continue
        if line.startswith(("{", "}", "[", "]", "index ", "--- ", "+++ ", "@@ ", "commit ", "Author:", "Date:")):
            continue
        if len(line) >= MIN_QUOTE_CHARS and len(line.split()) >= MIN_QUOTE_WORDS:
            candidates.append(line[:200].rstrip())
    # Prefer diff +/- lines, error messages, or lines with distinctive tokens.
    candidates.sort(
        key=lambda ln: (
            0 if ln.startswith(("-", "+")) else (1 if any(k in ln.lower() for k in ("error", "message", "denied", "failed", "missing", "mismatch", "removed", "disabled")) else 2),
            -len(distinctive_tokens(ln)),
            ln,
        )
    )
    for cand in candidates:
        if not ledger.contains_quote(ev.id, cand):
            continue
        hits = sum(1 for item in all_ev if ledger.contains_quote(item.id, cand))
        if hits <= MAX_QUOTE_EVIDENCE_HITS:
            return cand
    return None


def _build_code_claims(
    triage_res: TriageResult,
    inv_res: InvestigationResult,
    ledger: EvidenceLedger,
    *,
    mask_session: MaskSession,
) -> tuple[list[Claim], list[str], str | None]:
    """Deterministically build up to ``MAX_PACKAGE_CLAIMS`` grounded claims by code.

    Includes:
    - False alarm: claims from unflagged evidence IDs cited by triage.
    - Real incident: primary hypothesis verdict (with diff hunk pair for commits),
      symptom claim (first-failure or signal evidence), corroboration claims
      (one per distinct evidence kind), and a bridge claim linking first-failure
      and cause evidence via shared identifier tokens.
    """
    all_ev = ledger.all()
    by_id = {ev.id: ev for ev in all_ev}
    flagged = {f.evidence_id for f in ledger.injection_flags()}
    claims: list[Claim] = []
    symptom_ev_ids: list[str] = []
    used_ev_ids: set[str] = set()
    used_kinds: set[str] = set()
    primary_ev_id: str | None = None

    def _append_claim(ev: Evidence, label: str, quote: str | None = None) -> bool:
        if len(claims) >= MAX_PACKAGE_CLAIMS or ev.id in used_ev_ids:
            return False
        q = quote if quote is not None else _extract_verbatim_quote(ev, ledger, all_ev)
        if not q or len(q) < MIN_QUOTE_CHARS or len(q.split()) < MIN_QUOTE_WORDS:
            return False
        if not ledger.contains_quote(ev.id, q):
            return False
        hits = sum(1 for item in all_ev if ledger.contains_quote(item.id, q))
        if hits > MAX_QUOTE_EVIDENCE_HITS:
            return False
        stmt = _clean_text(f"{label} ({ev.id}): {q[:140]}", mask_session)
        claims.append(
            Claim(
                id=f"C{len(claims) + 1}",
                statement=stmt,
                evidence_ids=[ev.id],
                quote=q,
            )
        )
        used_ev_ids.add(ev.id)
        used_kinds.add(ev.kind)
        return True

    # 2d) FALSE ALARM: build claims from unflagged evidence IDs cited by triage.
    if not triage_res.is_real_incident:
        for eid in triage_res.evidence_ids:
            if len(claims) >= MAX_PACKAGE_CLAIMS:
                break
            ev = by_id.get(eid)
            if ev is None or ev.id in flagged or ev.kind == "empty_result":
                continue
            _append_claim(ev, f"False-alarm evidence {ev.kind}")
        # Fallback if triage cited fewer than 2 items: pick unflagged maintenance/health evidence.
        if not claims:
            for ev in all_ev:
                if len(claims) >= 2:
                    break
                if ev.id in flagged or ev.kind == "empty_result":
                    continue
                low = ev.content.lower()
                if any(k in low for k in ("maintenance", "scheduled", "healthy", "200", "ok")):
                    _append_claim(ev, f"False-alarm evidence {ev.kind}")
        return claims, [], None

    # 1. Primary hypothesis's already-verified verdict.
    primary_eval = next(
        (
            e
            for e in inv_res.evaluations
            if e.hypothesis_id == inv_res.supported_hypothesis_id
            and e.verdict == "supports"
            and e.evidence_id
            and e.evidence_id in by_id
            and e.evidence_id not in flagged
            and e.quote
            and ledger.contains_quote(e.evidence_id, e.quote)
        ),
        None,
    )
    if primary_eval is not None and primary_eval.evidence_id and primary_eval.quote:
        ev = by_id[primary_eval.evidence_id]
        # Prefer verbatim diff hunk removed/added pair for git_commit evidence (Step 10d #2).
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
            used_kinds.add(ev.kind)
            primary_ev_id = ev.id
        else:
            quote = primary_eval.quote.strip()
            if _append_claim(ev, primary_eval.statement, quote):
                primary_ev_id = ev.id

    comp_low = (triage_res.first_affected_component or "").strip().lower()

    # 2a) SYMPTOM claim: verbatim line from first-failure evidence or signal evidence.
    sym_candidates = [
        ev
        for ev in all_ev
        if ev.id not in flagged
        and ev.id != primary_ev_id
        and ev.kind != "empty_result"
        and (
            _is_error_evidence(ev)
            or ev.id in triage_res.evidence_ids
            or any(
                tag in str(ev.metadata.get("reference", "")).lower()
                for tag in ("alert", "ticket", "signal")
            )
        )
    ]
    sym_candidates.sort(
        key=lambda ev: (
            0 if (comp_low and comp_low != "unknown" and str(ev.metadata.get("component", "")).strip().lower() == comp_low) else 1,
            0 if (comp_low and comp_low != "unknown" and comp_low in ev.content.lower()) else 1,
            0 if _is_error_evidence(ev) else 1,
            0 if ev.id in triage_res.evidence_ids else 1,
            ev.timestamp.timestamp() if ev.timestamp else float("inf"),
            ev.id,
        )
    )
    for ev in sym_candidates:
        if _append_claim(ev, f"Symptom {ev.kind} evidence"):
            if _is_error_evidence(ev):
                symptom_ev_ids.append(ev.id)
            break

    # 2b) CORROBORATION claims: one verified quote per distinct evidence kind (up to cap).
    if primary_eval is not None:
        corrob_candidates = [
            ev
            for ev in all_ev
            if ev.id not in flagged
            and ev.id not in used_ev_ids
            and ev.kind != "empty_result"
            and ev.kind not in used_kinds
            and (_is_error_evidence(ev) or ev.kind in ("git_commit", "config", "json_record", "log_chunk"))
        ]
        corrob_candidates.sort(
            key=lambda ev: (
                0 if (comp_low and comp_low != "unknown" and str(ev.metadata.get("component", "")).strip().lower() == comp_low) else 1,
                0 if (comp_low and comp_low != "unknown" and comp_low in ev.content.lower()) else 1,
                0 if _is_error_evidence(ev) else 1,
                0 if ev.id in triage_res.evidence_ids else 1,
                ev.timestamp.timestamp() if ev.timestamp else float("inf"),
                ev.id,
            )
        )
        for ev in corrob_candidates:
            if len(claims) >= MAX_PACKAGE_CLAIMS - 1:
                break
            if ev.kind in used_kinds:
                continue
            if _append_claim(ev, f"Corroborating {ev.kind} evidence"):
                if _is_error_evidence(ev) and ev.id not in symptom_ev_ids:
                    symptom_ev_ids.append(ev.id)

    # 2c) BRIDGE claim: evidence sharing identifier-like token with BOTH first-failure and cause.
    if primary_ev_id is not None and symptom_ev_ids and len(claims) < MAX_PACKAGE_CLAIMS:
        cause_toks = _bridge_identifier_tokens(by_id[primary_ev_id].content)
        sym_toks = _bridge_identifier_tokens(by_id[symptom_ev_ids[0]].content)
        if cause_toks and sym_toks:
            for ev in all_ev:
                if len(claims) >= MAX_PACKAGE_CLAIMS:
                    break
                if ev.id in flagged or ev.id in used_ev_ids or ev.kind == "empty_result":
                    continue
                ev_toks = _bridge_identifier_tokens(ev.content)
                if (ev_toks & cause_toks) and (ev_toks & sym_toks):
                    if _append_claim(ev, f"Bridge {ev.kind} evidence"):
                        break

    # Ensure symptom_ev_ids populated for ordering checks.
    for eid in triage_res.evidence_ids:
        if eid in by_id and eid not in flagged and eid not in symptom_ev_ids and eid != primary_ev_id:
            if _is_error_evidence(by_id[eid]):
                symptom_ev_ids.append(eid)
    if not symptom_ev_ids:
        for ev in all_ev:
            if ev.id not in flagged and ev.id != primary_ev_id and _is_error_evidence(ev):
                if comp_low and comp_low != "unknown" and (comp_low in str(ev.metadata.get("component", "")).lower() or comp_low in ev.content.lower()):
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

    # Assemble root_cause deterministically by CODE from verified claims (Step 10e #3).
    change_claim_verified = next(
        (c for c in verification.verified_claims if c.statement.startswith("Commit ")),
        None,
    )
    final_rc: str | None = None
    if triage_res.is_real_incident and verification.root_cause_verified and primary_ev_id is not None:
        final_rc = _assemble_root_cause_statement(
            verified_claims=verification.verified_claims,
            component=triage_res.first_affected_component,
            change_claim=change_claim_verified,
            mask_session=mask_session,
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
