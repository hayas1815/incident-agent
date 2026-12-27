from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator


def _require_utc_datetime(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("datetime must be timezone-aware")
    return value.astimezone(timezone.utc)


def _require_non_empty_text(value: str) -> str:
    if not value.strip():
        raise ValueError("value must not be empty or whitespace")
    return value


def _reject_blank_entries(values: list[str]) -> list[str]:
    for entry in values:
        if not entry.strip():
            raise ValueError("list entries must not be empty or whitespace")
    return values


def _require_non_empty_list(values: list[str]) -> list[str]:
    if not values:
        raise ValueError("list must not be empty")
    return _reject_blank_entries(values)


UtcDatetime = Annotated[datetime, AfterValidator(_require_utc_datetime)]
NonEmptyStr = Annotated[str, AfterValidator(_require_non_empty_text)]
NonEmptyStrList = Annotated[list[str], AfterValidator(_require_non_empty_list)]
StrListNoBlanks = Annotated[list[str], AfterValidator(_reject_blank_entries)]


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Signal(_StrictModel):
    id: str
    source: str
    kind: str
    summary: str
    timestamp: UtcDatetime | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class Evidence(_StrictModel):
    id: str
    source: str
    kind: str
    content: str
    timestamp: UtcDatetime | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class Hypothesis(_StrictModel):
    id: str
    statement: str
    status: Literal["supported", "rejected", "open"] = "open"
    supporting_evidence_ids: StrListNoBlanks = Field(default_factory=list)
    refuting_evidence_ids: StrListNoBlanks = Field(default_factory=list)
    # Structural template category assigned by template-driven hypothesis generation.
    cause_kind: Literal["change", "failure", "generic"] | None = None

    @model_validator(mode="after")
    def _validate_status_evidence(self) -> Hypothesis:
        if self.status == "supported" and not self.supporting_evidence_ids:
            raise ValueError("supported hypothesis requires supporting_evidence_ids")
        if self.status == "rejected" and not self.refuting_evidence_ids:
            raise ValueError("rejected hypothesis requires refuting_evidence_ids")
        return self


class Claim(_StrictModel):
    id: str
    statement: str
    evidence_ids: NonEmptyStrList
    quote: str | None = None


class CausalLink(_StrictModel):
    cause: str
    effect: str
    relation: str
    evidence_ids: NonEmptyStrList


CausalClassification = Literal[
    "CONFIRMED_CAUSE",
    "PROBABLE_CAUSE",
    "CONTRIBUTING_FACTOR",
    "INSUFFICIENT_EVIDENCE",
    "REJECTED_HYPOTHESIS",
]


class CounterfactualAssessment(_StrictModel):
    status: Literal["SUPPORTED", "NOT_TESTABLE", "CONTRADICTED"]
    basis_claim_ids: list[str] = Field(default_factory=list)
    basis_evidence_ids: list[str] = Field(default_factory=list)
    rationale: str


class AlternativeHypothesisAssessment(_StrictModel):
    hypothesis_id: str
    statement: str
    classification: CausalClassification
    evidence_ids: list[str] = Field(default_factory=list)
    rationale: str


class CorroborationSource(_StrictModel):
    kind: str
    source: str
    evidence_ids: list[str] = Field(default_factory=list)


class CausalAssessment(_StrictModel):
    classification: CausalClassification
    rationale: str
    root_cause_claim_ids: list[str] = Field(default_factory=list)
    corroboration: list[CorroborationSource] = Field(default_factory=list)
    counterfactual: CounterfactualAssessment
    alternative_hypotheses: list[AlternativeHypothesisAssessment] = Field(default_factory=list)
    ordering_status: Literal["ok", "risk", "reversed", "unknown"] = "unknown"
    eligible_for_remediation: bool = False

    @model_validator(mode="after")
    def _validate_eligibility(self) -> CausalAssessment:
        expected = self.classification == "CONFIRMED_CAUSE"
        if self.eligible_for_remediation != expected:
            raise ValueError(
                "eligible_for_remediation must be true only for CONFIRMED_CAUSE"
            )
        return self


class Confidence(_StrictModel):
    level: Literal["low", "medium", "high"]
    score: float = Field(ge=0.0, le=1.0)
    rationale: str


class Recommendation(_StrictModel):
    id: str
    action_type: Literal[
        "code",
        "config",
        "infrastructure",
        "permission",
        "data_correction",
        "wait",
        "escalate",
        "other",
    ]
    target: str
    proposed_change: str
    rationale: str
    risks: NonEmptyStrList
    impacted_components: list[str] = Field(default_factory=list)
    validation_plan: NonEmptyStr
    rollback: NonEmptyStr
    evidence_ids: NonEmptyStrList
    status: Literal["PROPOSED_NOT_APPLIED"] = "PROPOSED_NOT_APPLIED"


class ApprovalGate(_StrictModel):
    decision: Literal[
        "PENDING",
        "approve",
        "reject",
        "request_more_investigation",
    ] = "PENDING"
    reviewer: str | None = None
    decided_at: UtcDatetime | None = None
    notes: str | None = None


class IncidentSummary(_StrictModel):
    id: str
    title: str
    is_real_incident: bool
    failure_domain: str
    runner_up_domain: str | None = None
    severity: Literal["critical", "high", "medium", "low", "none", "unknown"]
    severity_justification: str
    first_affected_component: str | None = None
    grouped_signal_ids: list[str] = Field(default_factory=list)
    signals: list[Signal] = Field(default_factory=list)


class TimelineEvent(_StrictModel):
    timestamp: UtcDatetime
    description: str
    evidence_ids: StrListNoBlanks = Field(default_factory=list)


class DependencyTrace(_StrictModel):
    upstream: list[str] = Field(default_factory=list)
    downstream: list[str] = Field(default_factory=list)


class LoopRecord(_StrictModel):
    from_step: str
    to_step: str
    reason: str


class InvestigationSummary(_StrictModel):
    hypotheses: list[Hypothesis] = Field(default_factory=list)
    evidence: list[Evidence] = Field(default_factory=list)
    causal_links: list[CausalLink] = Field(default_factory=list)
    timeline: list[TimelineEvent] = Field(default_factory=list)
    dependency_trace: DependencyTrace = Field(default_factory=DependencyTrace)
    loops: list[LoopRecord] = Field(default_factory=list)


class Diagnosis(_StrictModel):
    symptom: str
    root_cause: str | None = None
    summary: str
    claims: list[Claim] = Field(default_factory=list)
    confidence: Confidence
    missing_evidence: list[str] = Field(default_factory=list)
    causal_assessment: CausalAssessment | None = None


class InjectionFlag(_StrictModel):
    evidence_id: str
    excerpt: str
    reason: str


class SecuritySummary(_StrictModel):
    injection_flags: list[InjectionFlag] = Field(default_factory=list)
    masked_count: int = Field(default=0, ge=0)


class UsageRecord(_StrictModel):
    model: str | None = None
    version: str | None = None
    prompt_hashes: list[str] = Field(default_factory=list)
    seed: int | None = None
    config: dict[str, Any] = Field(default_factory=dict)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    tool_calls: int = Field(default=0, ge=0)
    wall_clock_seconds: float = Field(default=0.0, ge=0.0)


class Package(_StrictModel):
    schema_version: str = "1.0.0"
    incident: IncidentSummary
    investigation: InvestigationSummary
    diagnosis: Diagnosis
    security: SecuritySummary
    recommendation: Recommendation | None = None
    approval_gate: ApprovalGate = Field(default_factory=ApprovalGate)
    usage: UsageRecord

    @model_validator(mode="after")
    def _validate_package_invariants(self) -> Package:
        gate = self.approval_gate
        if gate.decision != "PENDING":
            raise ValueError("Package approval_gate.decision must be PENDING")
        if (
            gate.reviewer is not None
            or gate.decided_at is not None
            or gate.notes is not None
        ):
            raise ValueError(
                "Package approval_gate reviewer, decided_at, and notes must be None"
            )

        seen_evidence_ids: set[str] = set()
        duplicate_evidence_ids: list[str] = []
        for item in self.investigation.evidence:
            if item.id in seen_evidence_ids:
                duplicate_evidence_ids.append(item.id)
            seen_evidence_ids.add(item.id)
        if duplicate_evidence_ids:
            dupes = ", ".join(sorted(set(duplicate_evidence_ids)))
            raise ValueError(f"Duplicate investigation.evidence IDs: {dupes}")

        unknown_refs: list[str] = []

        def _check(location: str, ref_id: str) -> None:
            if ref_id not in seen_evidence_ids:
                unknown_refs.append(f"{location} -> {ref_id}")

        for claim in self.diagnosis.claims:
            for ref_id in claim.evidence_ids:
                _check(f"diagnosis.claims[{claim.id}]", ref_id)

        for idx, link in enumerate(self.investigation.causal_links):
            for ref_id in link.evidence_ids:
                _check(f"investigation.causal_links[{idx}]", ref_id)

        for hyp in self.investigation.hypotheses:
            for ref_id in hyp.supporting_evidence_ids:
                _check(f"investigation.hypotheses[{hyp.id}].supporting", ref_id)
            for ref_id in hyp.refuting_evidence_ids:
                _check(f"investigation.hypotheses[{hyp.id}].refuting", ref_id)

        for idx, event in enumerate(self.investigation.timeline):
            for ref_id in event.evidence_ids:
                _check(f"investigation.timeline[{idx}]", ref_id)

        valid_flag_ids = seen_evidence_ids | {s.id for s in self.incident.signals}
        for idx, flag in enumerate(self.security.injection_flags):
            if flag.evidence_id not in valid_flag_ids:
                unknown_refs.append(
                    f"security.injection_flags[{idx}] -> {flag.evidence_id}"
                )

        if self.recommendation is not None:
            for ref_id in self.recommendation.evidence_ids:
                _check(f"recommendation[{self.recommendation.id}]", ref_id)

        if unknown_refs:
            joined = "; ".join(unknown_refs)
            raise ValueError(f"Unknown evidence ID references: {joined}")

        if self.diagnosis.root_cause is not None and not self.diagnosis.claims:
            raise ValueError("diagnosis.claims must be non-empty when root_cause is set")

        if self.recommendation is not None and self.diagnosis.root_cause is None:
            raise ValueError(
                "recommendation requires a verified root cause (diagnosis.root_cause must not be None)"
            )

        if self.recommendation is not None:
            assessment = self.diagnosis.causal_assessment
            if assessment is not None and (
                assessment.classification != "CONFIRMED_CAUSE"
                or not assessment.eligible_for_remediation
            ):
                raise ValueError(
                    "recommendation requires an eligible CONFIRMED_CAUSE causal assessment"
                )

        if (
            self.diagnosis.confidence.level == "high"
            and self.diagnosis.missing_evidence
        ):
            raise ValueError(
                "diagnosis.missing_evidence must be empty when confidence.level is high"
            )

        if not self.incident.is_real_incident:
            if self.diagnosis.root_cause is not None:
                raise ValueError(
                    "diagnosis.root_cause must be None when is_real_incident is False"
                )
            if self.recommendation is not None:
                raise ValueError(
                    "recommendation must be None when is_real_incident is False"
                )

        return self
