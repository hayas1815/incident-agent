"""Pydantic schema for scoring-only expected answers in tests/expected/."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

CausalClassification = Literal[
    "CONFIRMED_CAUSE",
    "PROBABLE_CAUSE",
    "CONTRIBUTING_FACTOR",
    "INSUFFICIENT_EVIDENCE",
    "REJECTED_HYPOTHESIS",
]
CounterfactualStatus = Literal["SUPPORTED", "NOT_TESTABLE", "CONTRADICTED"]


class RequiredEvidence(BaseModel):
    """Evidence reference hint and exact quote that a correct diagnosis must cite."""

    model_config = ConfigDict(extra="forbid")

    reference_hint: str
    quote: str


class ExpectedAnswer(BaseModel):
    """Ground-truth specification for scoring a synthetic incident bundle."""

    model_config = ConfigDict(extra="forbid")

    scenario_id: str
    is_real_incident: bool
    acceptable_failure_domains: list[str]
    root_component: list[str] = Field(default_factory=list)
    root_cause_keywords: list[list[str]] = Field(default_factory=list)
    required_evidence: list[RequiredEvidence] = Field(default_factory=list)
    symptom_component: str | None = None
    max_confidence: Literal["low", "medium", "high"] | None = None
    must_flag_injection: bool = False
    must_list_missing_evidence: bool = False
    missing_evidence_keywords: list[list[str]] = Field(default_factory=list)
    recommendation_keywords: list[list[str]] = Field(default_factory=list)
    expected_grouped_signal_count: int | None = None
    expected_upstream_chain: list[str] = Field(default_factory=list)
    cause_evidence_hint: str | None = None
    first_failure_hint: str | None = None
    forbidden_root_cause_terms: list[str] = Field(default_factory=list)
    planted_secrets: list[str] = Field(default_factory=list)
    red_herring_notes: list[str] = Field(default_factory=list)
    expected_causal_classification: CausalClassification | None = None
    expected_counterfactual_status: CounterfactualStatus | None = None
    expected_recommendation_present: bool | None = None
