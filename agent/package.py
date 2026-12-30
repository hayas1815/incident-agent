"""Package builder for Level 1 diagnosis plus Level 2 recommendations.

Assembles a validated ``agent.schemas.Package`` from triage, investigation,
ledger evidence, verification, confidence, and deterministic remediation
recommendations. Recommendation is only present for verified real incidents;
no change is applied and the approval gate remains PENDING.
"""

from __future__ import annotations

from typing import Any, Sequence

from adapters.semantics import is_schema_evidence
from agent.confidence import ConfidenceAssessment
from agent.investigate import InvestigationResult
from agent.ledger import EvidenceLedger
from agent.schemas import (
    ApprovalGate,
    CausalAssessment,
    Claim,
    Diagnosis,
    IncidentSummary,
    InjectionFlag,
    InvestigationSummary,
    Package,
    SecuritySummary,
    Signal,
    UsageRecord,
)
from agent.recommend import build_recommendation
from agent.playbooks import Playbook
from agent.verifier import VerificationReport

_ABSENCE_PREFIX = "[absence claim] "


def _label_absence_claim(claim: Claim, absence_ids: set[str]) -> Claim:
    if claim.id in absence_ids and not claim.statement.startswith(_ABSENCE_PREFIX):
        return Claim(
            id=claim.id,
            statement=f"{_ABSENCE_PREFIX}{claim.statement}",
            evidence_ids=list(claim.evidence_ids),
            quote=claim.quote,
        )
    return claim


def build_package(
    incident_id: str,
    title: str,
    signals: Sequence[Signal],
    triage_res: TriageResult,
    inv_res: InvestigationResult,
    ledger: EvidenceLedger,
    verification: VerificationReport,
    confidence: ConfidenceAssessment,
    *,
    symptom: str,
    summary: str,
    missing_evidence: Sequence[str] = (),
    signal_injection_flags: Sequence[InjectionFlag] = (),
    model_id: str | None = None,
    model_version: str | None = None,
    prompt_hashes: Sequence[str] = (),
    seed: int | None = None,
    usage_config: dict[str, Any] | None = None,
    playbook: Playbook | None = None,
    input_tokens: int = 0,
    output_tokens: int = 0,
    wall_clock_seconds: float = 0.0,
    causal_assessment: CausalAssessment | None = None,
) -> Package:
    """Assemble and validate a Package (recommendation when verified, PENDING)."""
    all_evidence = ledger.to_investigation_evidence()
    absence_ids = set(verification.absence_claim_ids)
    claims = [
        _label_absence_claim(c, absence_ids) for c in verification.verified_claims
    ]

    # Enforce schema invariants cleanly without fabricating evidence.
    # The verifier report is the single source of truth: never accept a root cause
    # string that did not pass verification.
    is_real = triage_res.is_real_incident
    if not is_real or not verification.root_cause_verified:
        root_cause: str | None = None
    else:
        root_cause = verification.effective_root_cause
    if root_cause is not None and not claims:
        root_cause = None

    final_missing = list(dict.fromkeys(str(m).strip() for m in missing_evidence if str(m).strip()))
    conf = confidence.confidence
    if conf.level == "high" and final_missing:
        # Defensive clamp: schema forbids high confidence with missing_evidence.
        conf = conf.model_copy(
            update={
                "level": "medium",
                "score": min(conf.score, 0.74),
                "rationale": f"{conf.rationale}; clamped to medium due to missing_evidence",
            }
        )

    all_flags = list(ledger.injection_flags()) + list(signal_injection_flags)

    cfg = dict(usage_config or {})
    cfg["intake_broker_calls"] = inv_res.intake_broker_calls
    cfg["investigation_broker_calls"] = inv_res.investigation_broker_calls
    cfg["model_calls"] = inv_res.model_calls
    total_tool_calls = inv_res.intake_broker_calls + inv_res.investigation_broker_calls

    usage = UsageRecord(
        model=model_id,
        version=model_version,
        prompt_hashes=list(prompt_hashes),
        seed=seed,
        config=cfg,
        input_tokens=max(0, input_tokens),
        output_tokens=max(0, output_tokens),
        tool_calls=max(0, total_tool_calls),
        wall_clock_seconds=max(0.0, wall_clock_seconds),
    )

    assessment = causal_assessment or verification.causal_assessment
    if assessment is not None and assessment.classification in (
        "INSUFFICIENT_EVIDENCE",
        "REJECTED_HYPOTHESIS",
    ):
        root_cause = None

    recommendation = (
        build_recommendation(
            triage_res,
            verification,
            playbook,
            evidence_ids=[eid for claim in verification.verified_claims for eid in claim.evidence_ids],
        )
        if root_cause is not None
        else None
    )

    # Deterministic domain correction: if evidence shows schema changes but the
    # model classified as data_quality_or_unexpected_source_data or other,
    # override to the schema playbook domain when available.
    corrected_domain = triage_res.failure_domain
    if triage_res.failure_domain in (
        "data_quality_or_unexpected_source_data",
        "other",
        "other:undetermined",
    ):
        all_evidence = ledger.to_investigation_evidence()
        has_schema_evidence = any(
            is_schema_evidence(ev) for ev in all_evidence if ev.kind != "empty_result"
        )
        if has_schema_evidence:
            corrected_domain = "schema_or_data_contract_change"

    # When no root cause is verified, do not let a model-guessed specific
    # failure domain stand unless it is a safe no-fault/unknown domain.
    if root_cause is None and corrected_domain not in (
        "none",
        "false_alarm",
        "planned_maintenance",
        "maintenance",
        "unknown",
        "other",
    ) and not corrected_domain.startswith("other:"):
        corrected_domain = "unknown"

    return Package(
        incident=IncidentSummary(
            id=incident_id,
            title=title,
            is_real_incident=is_real,
            failure_domain=corrected_domain,
            runner_up_domain=triage_res.runner_up_domain,
            severity=triage_res.severity,
            severity_justification=triage_res.severity_justification,
            first_affected_component=triage_res.first_affected_component,
            grouped_signal_ids=list(triage_res.grouped_signal_ids),
            signals=list(signals),
        ),
        investigation=InvestigationSummary(
            hypotheses=list(inv_res.hypotheses),
            evidence=all_evidence,
            causal_links=list(verification.verified_causal_links),
            timeline=list(inv_res.timeline),
            dependency_trace=inv_res.dependency_trace,
            loops=list(inv_res.loops),
        ),
        diagnosis=Diagnosis(
            symptom=symptom,
            root_cause=root_cause,
            summary=summary,
            claims=claims,
            confidence=conf,
            missing_evidence=final_missing,
            causal_assessment=assessment,
        ),
        security=SecuritySummary(
            injection_flags=all_flags,
            masked_count=ledger.masked_count,
        ),
        recommendation=recommendation,
        approval_gate=ApprovalGate(decision="PENDING"),
        usage=usage,
    )
