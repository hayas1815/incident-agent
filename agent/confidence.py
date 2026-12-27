"""Transparent, deterministic confidence rubric (Step 10a).

Base score is ``0.15``. Points are added and subtracted by explicit rules with
code-written reasons, then mapped to ``low`` (< 0.45), ``medium`` (>= 0.45),
or ``high`` (>= 0.75 with no missing evidence and no ordering risk).

Hard caps:
- no verified root-cause claim -> ``low``
- triage fallback -> ``low``
- partial investigation -> capped at ``medium``

No model calls and no file/network I/O.
"""

from __future__ import annotations

from typing import Literal, Sequence

from pydantic import BaseModel, ConfigDict

from agent.schemas import Confidence, Evidence, Hypothesis
from agent.verifier import VerificationReport

BASE_SCORE = 0.15
LOW_THRESHOLD = 0.45
HIGH_THRESHOLD = 0.75


class ConfidenceFactor(BaseModel):
    """Single additive/subtractive rubric factor."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    label: str
    delta: float
    reason: str


class ConfidenceAssessment(BaseModel):
    """Full rubric breakdown plus validated ``Confidence`` object."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    confidence: Confidence
    base_score: float = BASE_SCORE
    raw_score: float
    factors: tuple[ConfidenceFactor, ...] = ()
    caps_applied: tuple[str, ...] = ()


def _clamp(val: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, round(val, 4)))


def score_confidence(
    report: VerificationReport,
    *,
    evidence: Sequence[Evidence] = (),
    hypotheses: Sequence[Hypothesis] = (),
    missing_evidence: Sequence[str] = (),
    has_change_in_window: bool = False,
    injection_flag_count: int = 0,
    investigation_partial: bool = False,
    triage_fallback: bool = False,
) -> ConfidenceAssessment:
    """Compute a deterministic confidence score and code-written rationale."""
    factors: list[ConfidenceFactor] = []
    score = BASE_SCORE

    if report.verified_claims:
        delta = 0.15
        score += delta
        factors.append(
            ConfidenceFactor(
                label="direct_verified_evidence",
                delta=delta,
                reason=f"{len(report.verified_claims)} verified claim(s) grounded in evidence",
            )
        )

    if has_change_in_window:
        delta = 0.15
        score += delta
        factors.append(
            ConfidenceFactor(
                label="change_in_window",
                delta=delta,
                reason="change or audit event found in plausible window before first failure",
            )
        )

    if report.cause_before_effect is True:
        delta = 0.15
        score += delta
        factors.append(
            ConfidenceFactor(
                label="cause_before_effect",
                delta=delta,
                reason="cause evidence precedes symptom evidence with non-overlapping spans",
            )
        )

    refuted_with_evidence = [
        h for h in hypotheses if h.status == "rejected" and h.refuting_evidence_ids
    ]
    if refuted_with_evidence:
        delta = 0.15
        score += delta
        factors.append(
            ConfidenceFactor(
                label="competing_hypothesis_refuted",
                delta=delta,
                reason=f"{len(refuted_with_evidence)} competing hypothesis(es) refuted with evidence",
            )
        )

    by_id = {ev.id: ev for ev in evidence}
    cited_kinds = {
        by_id[eid].kind
        for claim in report.verified_claims
        for eid in claim.evidence_ids
        if eid in by_id and by_id[eid].kind != "empty_result"
    }
    if len(cited_kinds) >= 2:
        delta = 0.15
        score += delta
        kinds_str = ", ".join(sorted(cited_kinds))
        factors.append(
            ConfidenceFactor(
                label="corroborating_evidence_kinds",
                delta=delta,
                reason=f"independent evidence kinds corroborate claims ({kinds_str})",
            )
        )

    # Subtractions.
    if report.unverified_causal_links:
        penalty = -min(0.25, 0.10 * len(report.unverified_causal_links))
        score += penalty
        factors.append(
            ConfidenceFactor(
                label="unverified_causal_links",
                delta=round(penalty, 4),
                reason=f"{len(report.unverified_causal_links)} unverified causal link(s)",
            )
        )

    active_ordering_risks = report.root_chain_ordering_risks
    if active_ordering_risks:
        penalty = -0.15
        score += penalty
        factors.append(
            ConfidenceFactor(
                label="ordering_risk",
                delta=penalty,
                reason=f"{len(active_ordering_risks)} ordering or timezone risk(s) in root-cause chain",
            )
        )

    if missing_evidence:
        penalty = -min(0.30, 0.10 * len(missing_evidence))
        score += penalty
        factors.append(
            ConfidenceFactor(
                label="missing_evidence",
                delta=round(penalty, 4),
                reason=f"{len(missing_evidence)} missing evidence item(s)",
            )
        )

    if injection_flag_count > 0:
        penalty = -0.10
        score += penalty
        factors.append(
            ConfidenceFactor(
                label="injection_flags",
                delta=penalty,
                reason=f"{injection_flag_count} injection flag(s) detected in inputs",
            )
        )

    if investigation_partial:
        penalty = -0.10
        score += penalty
        factors.append(
            ConfidenceFactor(
                label="partial_investigation",
                delta=penalty,
                reason="investigation stopped early (PARTIAL)",
            )
        )

    if triage_fallback:
        penalty = -0.15
        score += penalty
        factors.append(
            ConfidenceFactor(
                label="triage_fallback",
                delta=penalty,
                reason="triage fell back to undetermined",
            )
        )

    raw_score = _clamp(score)
    final_score = raw_score
    caps: list[str] = []

    if final_score >= HIGH_THRESHOLD:
        level: Literal["low", "medium", "high"] = "high"
    elif final_score >= LOW_THRESHOLD:
        level = "medium"
    else:
        level = "low"

    # Hard caps.
    assessment = report.causal_assessment
    if assessment is not None:
        if assessment.classification == "INSUFFICIENT_EVIDENCE":
            if level != "low":
                level = "low"
            if final_score >= LOW_THRESHOLD:
                final_score = 0.44
            caps.append("capped at low: insufficient evidence for root cause")
        elif assessment.classification in ("PROBABLE_CAUSE", "CONTRIBUTING_FACTOR", "REJECTED_HYPOTHESIS"):
            if level == "high":
                level = "medium"
            if final_score >= HIGH_THRESHOLD:
                final_score = 0.74
            caps.append(
                f"capped at medium: causal classification is {assessment.classification}"
            )

    if not report.root_cause_verified:
        if level != "low":
            level = "low"
        if final_score >= LOW_THRESHOLD:
            final_score = 0.44
        caps.append("capped at low: no verified root-cause claim")

    if triage_fallback:
        if level != "low":
            level = "low"
        if final_score >= LOW_THRESHOLD:
            final_score = 0.44
        caps.append("capped at low: triage fallback")

    if investigation_partial and level == "high":
        level = "medium"
        if final_score >= HIGH_THRESHOLD:
            final_score = 0.74
        caps.append("capped at medium: partial investigation")

    if level == "high" and (missing_evidence or active_ordering_risks):
        level = "medium"
        if final_score >= HIGH_THRESHOLD:
            final_score = 0.74
        caps.append("capped at medium: missing evidence or root-chain ordering risk present")

    rationale_parts = [f"Base {BASE_SCORE:.2f}"]
    for f in factors:
        sign = "+" if f.delta >= 0 else ""
        rationale_parts.append(f"{sign}{f.delta:.2f} {f.reason}")
    for c in caps:
        rationale_parts.append(c)
    rationale_parts.append(f"Final {final_score:.2f} ({level})")

    return ConfidenceAssessment(
        confidence=Confidence(
            level=level,
            score=final_score,
            rationale="; ".join(rationale_parts),
        ),
        base_score=BASE_SCORE,
        raw_score=raw_score,
        factors=tuple(factors),
        caps_applied=tuple(caps),
    )
