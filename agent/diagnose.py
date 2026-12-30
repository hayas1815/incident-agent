"""Code-led, model-assisted diagnosis node (Step 10b/10c).

Builds root-cause, symptom, and corroborating claims deterministically by code
from the primary hypothesis's verified verdict and ledger evidence, asks the
model ONLY for concise wording of ``symptom``, ``root_cause``, ``summary``, and
optional ``causal_link_sentence`` (no model-supplied quotes or evidence IDs),
then runs all claims through the unchanged deterministic verifier and rubric.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass
from datetime import timedelta
from typing import Sequence

from pydantic import BaseModel, ConfigDict, Field

from adapters.semantics import (
    _CAMEL_BOUNDARY_RE,
    change_direction_annotation,
    classify_action_value,
    failure_fragment,
    failure_signal_rank,
    identifier_variants,
    is_audit_evidence,
    is_change_evidence,
    is_change_event_evidence,
    is_failure_evidence,
    is_recovery_evidence,
    is_schema_evidence,
    missing_field_identifier,
    parse_json_records,
    primary_component,
    quote_excluded_keys,
    quote_has_informative_content,
    quote_interesting_keys,
    quote_line_priority,
    schema_failure_present,
    strip_log_prefix,
    structured_change_fields,
    structured_resource_alias,
)
from agent.confidence import ConfidenceAssessment, score_confidence
from agent.investigate import InvestigationResult, _is_error_evidence
from agent.ledger import EvidenceLedger
from agent.schemas import CausalAssessment, CausalLink, Claim, Diagnosis, Evidence, Signal
from agent.triage import TriageResult
from agent.verifier import (
    MAX_QUOTE_EVIDENCE_HITS,
    MIN_QUOTE_CHARS,
    MIN_QUOTE_WORDS,
    VerificationReport,
    assess_causality,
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
from safety.injection_scan import has_injection_signal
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
_INT_RE = re.compile(r"\b(\d+)\b")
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
    return is_change_evidence(ev)


def _is_err_claim(c: Claim, by_id: dict[str, Evidence]) -> bool:
    ev = by_id.get(c.evidence_ids[0]) if c.evidence_ids else None
    if ev is None:
        # Evidence not in intake ledger (e.g. investigation search result).
        # Check the claim text for structural error indicators.
        text = (c.quote or c.statement or "").lower()
        return any(
            kw in text
            for kw in (
                "error", "fatal", "critical", "failed", "failure", "exception",
                "timeout", "denied", "rejected",
            )
        )
    return _is_error_evidence(ev)


def _change_claim_sort_key(
    c: Claim,
    by_id: dict[str, Evidence],
    schema_mismatch_present: bool,
) -> tuple[object, ...]:
    """Order verified change claims by structural evidence value.

    Prefers schema/data-contract evidence, then git commits, audit events, and
    config files. Within an equivalent class the most recent change wins (the
    last event before the failure is the best candidate; ties stay stable).
    """
    ev = by_id.get(c.evidence_ids[0]) if c.evidence_ids else None
    schema_bonus = ev is not None and (
        is_schema_evidence(ev) or schema_failure_present(ev)
    )
    is_csv = ev is not None and ev.kind in ("csv_rows", "csv_chunk")
    is_git = ev is not None and ev.kind == "git_commit"
    is_audit = ev is not None and is_audit_evidence(ev)
    ref_path = str(ev.metadata.get("reference", "")) if ev is not None else ""
    ts = (
        ev.timestamp.timestamp()
        if ev is not None and ev.timestamp is not None
        else float("-inf")
    )
    return (
        # Git commits are the most specific evidence of what changed; prefer them
        # over CSV/config claims so the alias path points to the actual modified file.
        0 if is_git else 1,
        # When evidence reports a missing/unknown field, the source CSV header
        # is the concrete data contract that changed; prefer it over commits.
        0 if (is_csv and schema_mismatch_present) else (0 if schema_bonus or is_csv else 1),
        0 if is_audit else 1,
        0 if ev is not None and ev.kind == "config" else 1,
        -ts,
        ref_path,
    )


def _change_phrase(claim: Claim, by_id: dict[str, Evidence]) -> str:
    """Extract a short root-cause change phrase from a change/audit claim.

    Reads structural diff lines and structured change fields from metadata/JSON
    records so role, resource, column, and config identifiers survive even when
    the quoted line is short. No incident-specific vocabulary is used.
    """
    text = claim.quote or claim.statement
    ref_path = ""
    ev: Evidence | None = None
    if claim.evidence_ids:
        ev = by_id.get(claim.evidence_ids[0])
        if ev is not None:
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
        if any(line.startswith("-") for line in target):
            if not any(word in phrase.lower() for word in ("removed", "omitted", "dropped")):
                phrase = _clean_text(phrase + " (removed/omitted)", None, max_len=150)
        nums_rem = [int(m) for line in target if line.startswith("-") for m in _INT_RE.findall(line)]
        nums_add = [int(m) for line in target if line.startswith("+") for m in _INT_RE.findall(line)]
        if nums_rem and nums_add and min(nums_add) < max(nums_rem):
            if not any(word in phrase.lower() for word in ("reduced", "lowered", "limit")):
                phrase = _clean_text(phrase + " (reduced/lowered limit)", None, max_len=150)
        return phrase, ref_path

    if ev is not None and (is_audit_evidence(ev) or is_change_evidence(ev)):
        fields = structured_change_fields(ev)
        if fields:
            action_value = next(
                (value for value in fields if classify_action_value(value)), None
            )
            annotation = change_direction_annotation(action_value)
            parts: list[str] = []
            for value in fields:
                if value not in parts:
                    parts.append(value)
                if value == action_value and annotation and annotation not in parts:
                    parts.append(annotation)
            # Split camelCase action values into component words so concepts like
            # "key" appear as standalone tokens for keyword matching.
            if action_value:
                for word in _CAMEL_BOUNDARY_RE.split(action_value):
                    word = word.strip().lower()
                    if len(word) >= 3 and word not in parts:
                        parts.append(word)
            phrase = _clean_text(" ".join(parts), None, max_len=120)
            if phrase:
                return phrase, ref_path

    # Generic config ``key: value`` or CSV header row.
    if ":" in text or "," in text:
        clean = text.replace('"', "").replace("{", "").replace("}", "")
        seg = _clean_text(clean, None, max_len=70)
        if seg:
            return seg, ref_path

    return _clean_text(text, None, max_len=70), ref_path


def _error_phrase(claim: Claim, by_id: dict[str, Evidence]) -> str:
    """Extract a short observed-failure phrase using structural evidence cues.

    The phrase is derived from the evidence's strongest failure line (via
    ``failure_fragment``), not the claim's verbatim quote: a claim quote may
    isolate an unrelated early line (a red herring) while the real failure
    appears later in the same chunk. The claim text is only a fallback when
    evidence has no failure line.
    """
    text = claim.quote or claim.statement
    ev = by_id.get(claim.evidence_ids[0]) if claim.evidence_ids else None
    frag = failure_fragment(ev, None) if ev is not None else ""
    if not frag:
        frag = text
        # Even without ledger evidence, strip log/timestamp prefix from the
        # quote to extract just the error message (e.g. "divide by zero"
        # rather than the full "TIMESTAMP ERROR component ..." line).
        stripped = strip_log_prefix(text)
        if stripped and len(stripped) < len(text):
            frag = stripped
    if missing_field_identifier(frag) is None and ev is not None:
        ident = missing_field_identifier(ev.content)
        if ident:
            frag = failure_fragment(ev, None) or frag
    return _clean_text(frag, None, max_len=70)


@dataclass(frozen=True)
class _FieldCauseGap:
    field_identifier: str
    observed_identifier: str | None
    evidence_claim_ids: tuple[str, ...]


def _field_identifier_parts(identifier: str) -> tuple[str, ...]:
    camel_split = _CAMEL_BOUNDARY_RE.sub("_", identifier.strip())
    return tuple(part.lower() for part in re.findall(r"[A-Za-z0-9]+", camel_split))


def _field_identifiers_are_aliases(expected: str, observed: str) -> bool:
    """Recognize a conservative abbreviation alias without naming any field values."""
    left = _field_identifier_parts(expected)
    right = _field_identifier_parts(observed)
    if len(left) < 2 or len(left) != len(right):
        return False
    differing = [i for i, (a, b) in enumerate(zip(left, right)) if a != b]
    if len(differing) != 1:
        return False
    index = differing[0]
    short, long = sorted((left[index], right[index]), key=len)
    return (
        len(short) >= 3
        and long.startswith(short)
        and len(short) / len(long) >= 0.5
        and left[index + 1 :] == right[index + 1 :]
    )


def _identifier_occurs(text: str, identifier: str) -> bool:
    return re.search(
        r"(?<![A-Za-z0-9_])" + re.escape(identifier) + r"(?![A-Za-z0-9_])",
        text,
        re.IGNORECASE,
    ) is not None


def _csv_header(ev: Evidence) -> tuple[str, ...]:
    if ev.kind not in ("csv_rows", "csv_chunk"):
        return ()
    first_line = next((line for line in ev.content.splitlines() if line.strip()), "")
    if not first_line:
        return ()
    try:
        row = next(csv.reader(io.StringIO(first_line)))
    except (csv.Error, StopIteration):
        return ()
    fields = tuple(value.strip().strip("\"'") for value in row)
    if len(fields) < 2 or not all(
        re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]*", value) for value in fields
    ):
        return ()
    return fields


def _field_cause_gap(
    error_claim: Claim | None,
    change_claims: Sequence[Claim],
    verified_claims: Sequence[Claim],
    by_id: dict[str, Evidence],
) -> _FieldCauseGap | None:
    """Find missing-field failures whose verified change evidence is unrelated.

    A field-specific failure is not confirmed by an unrelated config/commit change.
    A similar field in a verified source header is useful evidence for a probable
    schema mismatch, but confirmation still requires a cited change that names the
    expected field (or an explicit mapping containing it).
    """
    candidate_claims: list[Claim] = []
    if error_claim is not None:
        candidate_claims.append(error_claim)
    for claim in verified_claims:
        if claim not in candidate_claims:
            candidate_claims.append(claim)

    field_identifier: str | None = None
    selected_error_claim: Claim | None = None
    for candidate in candidate_claims:
        error_texts = [candidate.quote or "", candidate.statement]
        for evidence_id in candidate.evidence_ids:
            ev = by_id.get(evidence_id)
            if ev is not None:
                error_texts.append(ev.content)
        field_identifier = next(
            (
                identifier
                for text in error_texts
                if (identifier := missing_field_identifier(text))
            ),
            None,
        )
        if field_identifier:
            selected_error_claim = candidate
            break
    if not field_identifier or selected_error_claim is None:
        return None

    for claim in change_claims:
        claim_ev = by_id.get(claim.evidence_ids[0]) if claim.evidence_ids else None
        # A source-file header observes current data; it is not a change that can
        # confirm the field contract. Only actual change claims may link the field.
        if claim_ev is not None and claim_ev.kind in ("csv_rows", "csv_chunk"):
            continue
        change_text = " ".join((claim.quote or "", claim.statement))
        if _identifier_occurs(change_text, field_identifier):
            return None

        # Generic config keys are not field-contract evidence. Only a change
        # that names the missing field (or a concrete alias of it) can confirm
        # the field cause.
        change_identifiers = set(
            re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\b", change_text)
        )
        for candidate in change_identifiers:
            if candidate.lower() in ("field", "column", "attribute", "property"):
                continue
            if (
                len(candidate) >= 4
                and _field_identifiers_are_aliases(field_identifier, candidate)
            ):
                return None

    header_matches: list[tuple[str, str]] = []
    for claim in verified_claims:
        for evidence_id in claim.evidence_ids:
            ev = by_id.get(evidence_id)
            if ev is None:
                continue
            for observed in _csv_header(ev):
                if observed.lower() == field_identifier.lower() or _field_identifiers_are_aliases(
                    field_identifier, observed
                ):
                    header_matches.append((observed, claim.id))

    unique_fields = {field.lower(): field for field, _ in header_matches}
    observed_identifier = next(iter(unique_fields.values())) if len(unique_fields) == 1 else None
    support_claim_ids = [selected_error_claim.id]
    if observed_identifier is not None:
        support_claim_ids.extend(
            claim_id
            for field, claim_id in header_matches
            if field.lower() == observed_identifier.lower()
        )
    return _FieldCauseGap(
        field_identifier=field_identifier,
        observed_identifier=observed_identifier,
        evidence_claim_ids=tuple(dict.fromkeys(support_claim_ids)),
    )


def _field_gap_root_cause(
    component: str | None,
    gap: _FieldCauseGap,
    mask_session: MaskSession,
) -> str:
    component_name = component if component and component.lower() != "unknown" else "affected component"
    if gap.observed_identifier and gap.observed_identifier.lower() != gap.field_identifier.lower():
        detail = (
            f"the source header has similar field '{gap.observed_identifier}', "
            f"suggesting a possible field rename, but no verified change maps it "
            f"to '{gap.field_identifier}'"
        )
    elif gap.observed_identifier:
        detail = (
            f"the inspected source header contains '{gap.field_identifier}', "
            "so the failing input or contract remains unverified"
        )
    else:
        detail = (
            "available evidence does not link a change to required field "
            f"'{gap.field_identifier}'"
        )
    return _clean_text(
        f"{component_name}: probable schema/data-contract issue; the error reports "
        f"missing field '{gap.field_identifier}', and {detail}",
        mask_session,
    )


def _downgrade_field_gap_assessment(
    assessment: CausalAssessment,
    gap: _FieldCauseGap,
    supported_hypothesis_id: str | None,
) -> CausalAssessment:
    rationale = (
        f"field-level failure names '{gap.field_identifier}', but no verified change "
        "claim links that field to the proposed cause"
    )
    alternatives = getattr(assessment, "alternative_hypotheses", [])
    updated_alternatives = [
        item.model_copy(
            update={"classification": "PROBABLE_CAUSE", "rationale": rationale}
        )
        if item.hypothesis_id == supported_hypothesis_id
        and item.classification == "CONFIRMED_CAUSE"
        else item
        for item in alternatives
    ]
    return assessment.model_copy(
        update={
            "classification": "PROBABLE_CAUSE",
            "rationale": rationale,
            "root_cause_claim_ids": list(gap.evidence_claim_ids),
            "alternative_hypotheses": updated_alternatives,
            "eligible_for_remediation": False,
        }
    )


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

    # If the verified change/audit evidence names a concrete changed resource,
    # lead the preamble with it so the root-cause statement names the changed
    # resource (e.g. a BigQuery dataset or IAM policy) ahead of the symptom
    # component and file path.
    if change_claim is not None and change_claim.evidence_ids:
        change_ev = by_id.get(change_claim.evidence_ids[0])
        resource_alias = structured_resource_alias(change_ev) if change_ev is not None else None
        if resource_alias:
            first_tok = comp_disp.split()[0] if comp_disp.split() else ""
            if first_tok.lower() != resource_alias.lower():
                comp_disp = f"{resource_alias} {comp_disp}"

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
        comp_tokens.update(identifier_variants(component.lower()))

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
    statement_tokens: set[str] = set()
    for c in verified_claims:
        if c.quote:
            quote_tokens.update(distinctive_tokens(c.quote))
        statement_tokens.update(distinctive_tokens(c.statement))
    all_tokens = quote_tokens | statement_tokens

    cand_clean = _clean_text(candidate, mask_session) if candidate else ""
    if cand_clean:
        cand_toks = distinctive_tokens(cand_clean)
        shared = cand_toks & all_tokens
        shared_quote = cand_toks & quote_tokens
        # Reject any snake_case identifier absent from the ledger; require
        # substantive overlap with the verified claims and at least one token
        # drawn from a verbatim quote (template prose has none).
        invented = [
            ident
            for ident in _IDENT_NAME_RE.findall(cand_clean.lower())
            if ident not in ledger_text_low
        ]
        if len(shared) >= 2 and shared_quote and not invented:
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
    interesting_keys = quote_interesting_keys()
    excluded_keys = quote_excluded_keys()
    # Structured JSON/YAML/audit records: include a contiguous multi-line block so
    # key fields stay together in one quote.
    for start_idx, raw in enumerate(raw_lines):
        if any(_json_key_in_line(raw, key) for key in interesting_keys):
            end = min(len(raw_lines), start_idx + 6)
            window = " ".join(" ".join(raw_lines[start_idx:end]).split())
            if len(window) >= MIN_QUOTE_CHARS:
                candidates.append(window[:240].rstrip())
            if len(candidates) >= 4:
                break
    for raw in raw_lines:
        line = " ".join(raw.split()).strip()
        if not line:
            continue
        if line.startswith(("{", "}", "[", "]", "index ", "--- ", "+++ ", "@@ ", "commit ", "Author:", "Date:")):
            continue
        if any(_json_key_in_line(line, key) for key in excluded_keys):
            continue
        if has_injection_signal(line):
            continue
        if len(line) >= MIN_QUOTE_CHARS:
            candidates.append(line[:220].rstrip())
    # Prefer diff +/- lines, anomalous/structured lines, then distinctive tokens.
    candidates.sort(
        key=lambda ln: (
            quote_line_priority(ln),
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


def _json_key_in_line(line: str, key: str) -> bool:
    low = line.lower()
    key_low = key.lower()
    return f'"{key_low}"' in low or f"{key_low}:" in low or f"'{key_low}'" in low


def _is_weak_model_quote(q: str) -> bool:
    low = q.strip().lower()
    if low.startswith(("{", "}")):
        return True
    if parse_json_records(q):
        if any(_json_key_in_line(low, key) for key in quote_interesting_keys()):
            return False
        return not quote_has_informative_content(q)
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
        variants = identifier_variants(comp_low)
        return (
            comp_low == meta_comp
            or any(variant in ref or variant in content for variant in variants)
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
            and (is_recovery_evidence(ev) or is_change_event_evidence(ev))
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
            and (schema_failure_present(ev) or is_schema_evidence(ev))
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
                or ev.kind == "config"
            )
        ]
        schemaish.sort(
            key=lambda ev: (
                0 if ev.kind in ("csv_rows", "csv_chunk") else 1,
                0 if is_schema_evidence(ev) else 1,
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
        # Prefer full file chunks over search excerpts: a chunk carries the
        # complete failure context (e.g. an OutOfMemoryError line) while an
        # excerpt may isolate an unrelated single line (a red herring).
        cands.sort(
            key=lambda ev: (
                0 if ev.kind == "log_chunk" else (1 if ev.kind.startswith("log") else 2),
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
        is_audit = is_audit_evidence(ev)
        is_err = (
            _is_error_evidence(ev)
            or schema_failure_present(ev)
            or is_failure_evidence(ev)
        )
        is_search = ev.kind in ("log_search_excerpt", "search_excerpt")
        comp_hit = _comp_match(ev)
        # Tier 0: component-attributed error; 1: audit/config change; 2: other
        # change (git); 3: other error; 4: rest. Search excerpts demoted last.
        if is_err and comp_hit:
            tier = 0
        elif is_audit or ev.kind == "config":
            tier = 1
        elif ev.kind == "git_commit" or is_change_evidence(ev):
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
    # Try every clean line of the flagged evidence and prefer genuine failure
    # observations (e.g. an HTTP 403 line sitting beside an injected instruction)
    # over benign lines such as "Request started", so a real observed failure is
    # still citable without repeating the injected text.
    _MIN_QUOTE_LEN = 20
    _FAILURE_LINE_RE = re.compile(
        r"(?i)\b(?:ERROR|FATAL|CRITICAL|WARN|WARNING|denied|reject|refus|fail(?:ure|ed)?|exception|timeout|HTTP\s*[45]\d\d)\b"
    )
    for ev in all_ev:
        if len(claims) >= MAX_PACKAGE_CLAIMS:
            break
        if ev.id not in flagged or ev.id in used_ev_ids or ev.kind == "empty_result":
            continue
        tried: set[str] = set()
        candidates: list[tuple[int, int, str]] = []
        for raw in ev.content.splitlines():
            line = " ".join(raw.split()).strip()
            if not line or line in tried:
                continue
            tried.add(line)
            if line.startswith(("{", "}", "[", "]", "index ", "--- ", "+++ ", "@@ ", "commit ", "Author:", "Date:")):
                continue
            if has_injection_signal(line):
                continue
            if len(line) < _MIN_QUOTE_LEN:
                continue
            if not ledger.contains_quote(ev.id, line):
                continue
            if _distinct_quote_hits(ledger, all_ev, line) > MAX_QUOTE_EVIDENCE_HITS:
                continue
            is_fail = 0 if _FAILURE_LINE_RE.search(line) else 1
            candidates.append((is_fail, -len(distinctive_tokens(line)), line))
        if not candidates:
            continue
        candidates.sort()
        line = candidates[0][2]
        if _append_claim(ev, f"Corroborating {ev.kind} evidence", line):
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
    # Include investigation search evidence (e.g. log_search_excerpt created
    # during widening) so that error claims referencing it can be evaluated
    # even though the evidence was not part of intake.
    if inv_res is not None:
        for ev in getattr(inv_res, "evidence", ()) or ():
            if ev.id not in by_id:
                by_id[ev.id] = ev
    flagged_ids = {f.evidence_id for f in ledger.injection_flags()}
    schema_mismatch_present = any(
        schema_failure_present(ev)
        for ev in ledger.all()
        if ev.id not in flagged_ids
    )

    change_claim_verified = None
    alias_path: str | None = None
    change_cands = [
        c for c in verification.verified_claims if _is_change_claim(c, by_id)
    ]
    change_cands.sort(
        key=lambda c: _change_claim_sort_key(c, by_id, schema_mismatch_present)
    )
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
    field_cause_gap: _FieldCauseGap | None = None
    resolved_comp = bool(
        triage_res.first_affected_component
        and triage_res.first_affected_component.lower() not in ("none", "unknown", "")
    )
    field_cause_gap = _field_cause_gap(
        next(
            (
                c for c in verification.verified_claims
                if _is_err_claim(c, by_id)
            ),
            None,
        ),
        change_cands,
        verification.verified_claims,
        by_id,
    )

    if resolved_comp and verification.verified_claims and change_claim_verified is not None:
        # Prefer an error/symptom evidence claim for the observed-failure fact.
        # Rank error claims by structural failure strength (structured message,
        # failure log level, failure status), then by component attribution, so
        # unrelated noise logs do not win.
        def _err_rank(c: Claim) -> tuple[int, int, int, str]:
            ev = by_id.get(c.evidence_ids[0]) if c.evidence_ids else None
            if ev is not None:
                signal_rank = failure_signal_rank(ev)
                log_first = 0 if ev.kind in ("log_chunk", "log_search_excerpt") else 1
            else:
                # Evidence not in intake ledger (e.g. investigation search
                # result). Derive signal rank from claim text.
                text = (c.quote or c.statement or "").lower()
                if any(kw in text for kw in ("error", "fatal", "critical")):
                    signal_rank = 0
                elif any(kw in text for kw in ("warn", "warning")):
                    signal_rank = 1
                else:
                    signal_rank = 9
                # Treat log-style quoted lines (timestamp + level) as log evidence.
                import re
                log_first = 0 if re.search(
                    r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}\s+(ERROR|FATAL|CRITICAL|WARN|WARNING)\b",
                    text,
                    re.IGNORECASE,
                ) else 1
            comp_tok = (triage_res.first_affected_component or "").strip().lower()
            blob = ((c.quote or "") + " " + (ev.content if ev is not None else "")).lower()
            comp_hit = 0 if comp_tok and comp_tok in blob else 1
            # Signal strength first (structured message field = 0, error log = 1),
            # then prefer log evidence for tie-breaking.
            return (signal_rank, log_first, comp_hit, c.id)

        err_cands = [
            c for c in verification.verified_claims
            if not _is_change_claim(c, by_id) and _is_err_claim(c, by_id)
        ]
        err_cands.sort(key=_err_rank)
        err_claim = err_cands[0] if err_cands else None
        if field_cause_gap is None:
            field_cause_gap = _field_cause_gap(
                err_claim,
                change_cands,
                verification.verified_claims,
                by_id,
            )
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
        if field_cause_gap is not None:
            final_rc = _field_gap_root_cause(
                triage_res.first_affected_component,
                field_cause_gap,
                mask_session,
            )
            draft_summary = final_rc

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

    # Deterministic Pass 3 causal classification: the boolean grounding result
    # alone is not enough to describe or gate causal strength.
    assessment_diag = Diagnosis(
        symptom=draft_symptom,
        root_cause=final_rc,
        summary=draft_summary,
        claims=list(verification.verified_claims),
        confidence=provisional_diag.confidence,
        missing_evidence=list(draft_missing),
    )
    causal_assessment = assess_causality(
        assessment_diag,
        ledger,
        graph,
        verified_claims=verification.verified_claims,
        verified_causal_links=verification.verified_causal_links,
        unverified_causal_links=verification.unverified_causal_links,
        hypotheses=inv_res.hypotheses,
        supported_hypothesis_id=inv_res.supported_hypothesis_id,
        ordering_risks=verification.ordering_risks,
        root_chain_ordering_risks=verification.root_chain_ordering_risks,
        cause_before_effect=verification.cause_before_effect,
        symptom_equals_root_cause=verification.symptom_equals_root_cause,
        cause_component=effective_cause_comp,
        symptom_evidence_ids=symptom_ev_ids,
        root_cause_claim_ids=(
            list(field_cause_gap.evidence_claim_ids)
            if field_cause_gap is not None
            else None
        ),
        root_cause_present=bool(final_rc),
    )
    # Defensive package invariant: a missing-field failure cannot be confirmed
    # when the cited change never names the missing field or a concrete alias.
    missing_field_ids: list[str] = []
    for claim in verification.verified_claims:
        texts = [claim.quote or "", claim.statement]
        for evidence_id in claim.evidence_ids:
            ev = by_id.get(evidence_id)
            if ev is not None:
                texts.append(ev.content)
        for text in texts:
            identifier = missing_field_identifier(text)
            if identifier:
                missing_field_ids.append(identifier)
    missing_field_ids = list(dict.fromkeys(missing_field_ids))

    true_change_claims = [
        c
        for c in change_cands
        if not (
            (ev := by_id.get(c.evidence_ids[0]) if c.evidence_ids else None) is not None
            and ev.kind in ("csv_rows", "csv_chunk")
        )
    ]
    if missing_field_ids and true_change_claims and field_cause_gap is None:
        def _change_links_any_field(claim: Claim) -> bool:
            change_text = " ".join((claim.quote or "", claim.statement))
            change_identifiers = re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\b", change_text)
            return any(
                _identifier_occurs(change_text, identifier)
                or any(
                    len(candidate) >= 4
                    and _field_identifiers_are_aliases(identifier, candidate)
                    for candidate in change_identifiers
                )
                for identifier in missing_field_ids
            )

        change_links_field = any(
            _change_links_any_field(claim) for claim in true_change_claims
        )
        if not change_links_field:
            field_cause_gap = _FieldCauseGap(
                field_identifier=missing_field_ids[0],
                observed_identifier=None,
                evidence_claim_ids=tuple(
                    claim.id
                    for claim in verification.verified_claims
                    if claim.evidence_ids
                ),
            )

    if field_cause_gap is not None:
        causal_assessment = _downgrade_field_gap_assessment(
            causal_assessment,
            field_cause_gap,
            inv_res.supported_hypothesis_id,
        )
        final_rc = _field_gap_root_cause(
            triage_res.first_affected_component,
            field_cause_gap,
            mask_session,
        )
        draft_summary = final_rc
    if causal_assessment.classification in (
        "INSUFFICIENT_EVIDENCE",
        "REJECTED_HYPOTHESIS",
    ):
        final_rc = None
        verification = verification.model_copy(
            update={
                "root_cause_verified": False,
                "effective_root_cause": None,
                "causal_assessment": causal_assessment,
            }
        )
    elif final_rc is not None:
        verification = verification.model_copy(
            update={
                "root_cause_verified": True,
                "effective_root_cause": final_rc,
                "causal_assessment": causal_assessment,
            }
        )
    else:
        verification = verification.model_copy(
            update={"causal_assessment": causal_assessment}
        )

    # Build code-written missing_evidence items when verification rejects or lacks evidence.
    final_missing = list(dict.fromkeys(draft_missing))
    if field_cause_gap is not None:
        missing_link = (
            "verified change evidence linking required field "
            f"'{field_cause_gap.field_identifier}' to the proposed cause"
        )
        if field_cause_gap.observed_identifier:
            missing_link += f" (source header also contains '{field_cause_gap.observed_identifier}')"
        if missing_link not in final_missing:
            final_missing.append(missing_link)
    if verification.removed_claims and "verified supporting quote for rejected claim(s)" not in final_missing:
        final_missing.append("verified supporting quote for rejected claim(s)")
    if not verification.root_cause_verified and triage_res.is_real_incident:
        note = "direct verified evidence establishing root cause"
        if note not in final_missing:
            final_missing.append(note)
    if causal_assessment.classification in ("PROBABLE_CAUSE", "CONTRIBUTING_FACTOR"):
        note = (
            "stronger causal confirmation: "
            + causal_assessment.rationale
        )
        if note not in final_missing:
            final_missing.append(note)
    if fallback_reason and fallback_reason not in final_missing:
        final_missing.append(fallback_reason)

    # Universal evidence-class coverage gaps (generic, source-kind based).
    all_ev_final = ledger.all()
    joined_missing_low = " ".join(final_missing).lower()
    has_audit = any(
        is_audit_evidence(e)
        for e in all_ev_final
        if e.kind != "empty_result"
    )
    if not has_audit and "audit" not in joined_missing_low:
        final_missing.append(
            "No audit or IAM log evidence found: check administrative, permission, or policy changes before the anomaly"
        )
    has_change = any(
        is_change_evidence(e)
        for e in all_ev_final
        if e.kind != "empty_result"
    )
    if not has_change and not any(k in joined_missing_low for k in ("config", "git", "change")):
        final_missing.append(
            "No config, git, or change evidence found: check recent configuration or code changes"
        )
    has_logs = any(
        e.kind == "log" or ".log" in str(e.metadata.get("reference", "")).lower()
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
        causal_assessment=causal_assessment,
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
