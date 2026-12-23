"""Code-led, model-assisted diagnosis node (Step 10b).

Builds a causal-chain skeleton deterministically from triage and investigation
results, performs at most ONE small flat model call via ``GovernedClient`` to
draft a concise diagnosis, masks and length-caps all model text, then verifies
claims and scores confidence strictly with deterministic code.
"""

from __future__ import annotations

import re
from typing import Sequence

from pydantic import BaseModel, ConfigDict, Field

from agent.confidence import ConfidenceAssessment, score_confidence
from agent.investigate import InvestigationResult
from agent.ledger import EvidenceLedger
from agent.schemas import CausalLink, Claim, Diagnosis, Signal
from agent.triage import TriageResult
from agent.verifier import VerificationReport, verify_claims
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
MAX_CLAIMS = 5
MAX_SNIPPET_CHARS = 1200
MAX_SNIPPETS = 8
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class DiagnoseClaimOutput(BaseModel):
    """Flat claim output schema for the single diagnosis model call."""

    model_config = ConfigDict(extra="forbid")

    statement: str
    evidence_ids: list[str] = Field(default_factory=list)
    quote: str | None = None


class DiagnoseOutput(BaseModel):
    """Flat structured schema returned by the diagnosis model call."""

    model_config = ConfigDict(extra="forbid")

    symptom: str = ""
    root_cause: str | None = None
    summary: str = ""
    claims: list[DiagnoseClaimOutput] = Field(default_factory=list)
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
    """Draft, mask, verify, and score a Level 1 diagnosis."""
    skeleton_links = _build_causal_skeleton(triage_res, inv_res, ledger, graph)
    selected_ids = _select_diagnosis_evidence(triage_res, inv_res, ledger)

    default_symptom = (
        _clean_text(signals[0].summary, mask_session)
        if signals
        else "Incident signal observed"
    )
    symptom_ev_ids = list(triage_res.evidence_ids)
    if not symptom_ev_ids and selected_ids:
        symptom_ev_ids = [selected_ids[0]]

    # Check whether a change event exists in window before earliest signal.
    has_change = False
    earliest_sig_ts = min(
        (s.timestamp for s in signals if s.timestamp is not None),
        default=None,
    )
    if earliest_sig_ts is not None and inv_res.timeline:
        from datetime import timedelta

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
    draft_root_cause: str | None = None
    draft_summary = "No root cause verified from available evidence."
    draft_claims: list[Claim] = []
    draft_missing: list[str] = list(inv_res.missing_evidence)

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
        user_body = _build_prompt_body(signals, triage_res, inv_res, ledger, selected_ids)
        req = ModelRequest(
            system=system_prompt,
            messages=[ModelMessage(role="user", content=user_body)],
            max_output_tokens=768,
            response_schema=DiagnoseOutput,
            purpose="diagnose",
        )
        try:
            resp = client.complete(req)
            if resp.prompt_hash:
                prompt_hashes.append(resp.prompt_hash)
            parsed = resp.parsed
            if isinstance(parsed, DiagnoseOutput):
                if parsed.symptom.strip():
                    draft_symptom = _clean_text(parsed.symptom, mask_session)
                if parsed.root_cause and parsed.root_cause.strip():
                    draft_root_cause = _clean_text(parsed.root_cause, mask_session)
                if parsed.summary.strip():
                    draft_summary = _clean_text(parsed.summary, mask_session)
                for idx, raw_claim in enumerate(parsed.claims[:MAX_CLAIMS], start=1):
                    ev_ids = [eid.strip() for eid in raw_claim.evidence_ids if eid.strip()]
                    stmt = _clean_text(raw_claim.statement, mask_session)
                    if not ev_ids or not stmt:
                        continue
                    quote = (
                        _clean_text(raw_claim.quote, mask_session, max_len=240)
                        if raw_claim.quote and raw_claim.quote.strip()
                        else None
                    )
                    draft_claims.append(
                        Claim(
                            id=f"C{idx}",
                            statement=stmt,
                            evidence_ids=ev_ids,
                            quote=quote,
                        )
                    )
                for item in parsed.missing_evidence:
                    cleaned = _clean_text(item, mask_session, max_len=200)
                    if cleaned and cleaned not in draft_missing:
                        draft_missing.append(cleaned)
            else:
                fallback_reason = "model returned unparsed diagnosis output"
        except (BudgetExceeded, ContextTooLarge, EgressBlocked, InvalidModelOutput, ProviderError) as exc:
            fallback_reason = f"diagnosis fallback: {type(exc).__name__}"
            draft_root_cause = None

    provisional_diag = Diagnosis(
        symptom=draft_symptom,
        root_cause=draft_root_cause if triage_res.is_real_incident else None,
        summary=draft_summary,
        claims=draft_claims,
        confidence={"level": "low", "score": 0.15, "rationale": "provisional"},  # type: ignore[arg-type]
        missing_evidence=draft_missing,
    )

    verification = verify_claims(
        provisional_diag,
        ledger,
        graph,
        hypotheses=inv_res.hypotheses,
        causal_links=skeleton_links,
        supported_hypothesis_id=inv_res.supported_hypothesis_id,
        cause_component=cause_component,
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

    final_diag = Diagnosis(
        symptom=draft_symptom,
        root_cause=verification.effective_root_cause if triage_res.is_real_incident else None,
        summary=draft_summary,
        claims=list(verification.verified_claims),
        confidence=conf_assessment.confidence,
        missing_evidence=final_missing,
    )

    return DiagnosisBundle(
        diagnosis=final_diag,
        verification=verification,
        confidence=conf_assessment,
        causal_links=verification.verified_causal_links,
        missing_evidence=tuple(final_missing),
        model_fallback_reason=fallback_reason,
        prompt_hashes=tuple(prompt_hashes),
    )
