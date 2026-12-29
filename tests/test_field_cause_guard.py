from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from agent.diagnose import (
    _downgrade_field_gap_assessment,
    _field_cause_gap,
    _field_gap_root_cause,
)
from agent.recommend import build_recommendation
from agent.run import run_pipeline
from agent.schemas import (
    CausalAssessment,
    Claim,
    CounterfactualAssessment,
    Evidence,
)
from agent.triage import TriageResult
from agent.verifier import VerificationReport
from llm.client import GovernedClient
from llm.types import GovernedConfig, LLMBudget, ModelRequest, ModelResponse
from safety.masker import MaskSession
from tests.incident_factory.cli import generate_scenario


class _ScriptedModel:
    is_offline = True
    model_id = "scripted-field-guard"
    model_version = "1"
    endpoint_host: str | None = None

    def complete(self, request: ModelRequest) -> ModelResponse:
        if request.purpose == "triage":
            payload: dict[str, Any] = {
                "is_real_incident": True,
                "real_vs_false_reason": "load failed with a field error",
                "failure_domain": "schema_or_data_contract_change",
                "runner_up_domain": None,
                "severity": "high",
                "severity_justification": "explicit error evidence",
                "first_affected_component": "customers_bq_load",
                "evidence_ids": [],
                "severity_evidence_ids": [],
                "missing_information": [],
            }
        elif request.purpose == "evaluate_hypothesis":
            payload = {
                "verdict": "inconclusive",
                "evidence_id": None,
                "quote": None,
                "reason": "no direct field/change link established",
            }
        else:
            payload = {
                "symptom": "Customer load failed",
                "root_cause": "Retry count changed before the failure",
                "summary": "The cause is uncertain.",
                "missing_evidence": [],
            }
        return ModelResponse(
            text=json.dumps(payload),
            parsed=None,
            input_tokens=10,
            output_tokens=10,
            model_id=self.model_id,
            model_version=self.model_version,
            latency_seconds=0.0,
            prompt_hash="field-guard-test",
        )


def _field_error_fixture() -> tuple[Claim, Claim, Claim, dict[str, Evidence]]:
    error = Evidence(
        id="E-001",
        source="logs",
        kind="json_record",
        content='{"message":"Field vendor_id not found in source file"}',
    )
    header = Evidence(
        id="E-002",
        source="files",
        kind="csv_rows",
        content="vend_id,region,segment\nV-10,north,retail",
    )
    unrelated_change = Evidence(
        id="E-003",
        source="git",
        kind="git_commit",
        content="-max_retries: 2\n+max_retries: 3",
    )
    error_claim = Claim(
        id="C-1",
        statement="Observed missing-field error",
        quote="Field vendor_id not found in source file",
        evidence_ids=[error.id],
    )
    header_claim = Claim(
        id="C-2",
        statement="Source CSV header",
        quote="vend_id,region,segment",
        evidence_ids=[header.id],
    )
    change_claim = Claim(
        id="C-3",
        statement="Retry configuration changed",
        quote="-max_retries: 2\n+max_retries: 3",
        evidence_ids=[unrelated_change.id],
    )
    return error_claim, header_claim, change_claim, {
        error.id: error,
        header.id: header,
        unrelated_change.id: unrelated_change,
    }


def test_unrelated_change_for_missing_field_is_probable_and_not_recommended() -> None:
    error_claim, header_claim, change_claim, by_id = _field_error_fixture()
    verified = [error_claim, header_claim, change_claim]

    gap = _field_cause_gap(error_claim, [change_claim], verified, by_id)

    assert gap is not None
    assert gap.field_identifier == "vendor_id"
    assert gap.observed_identifier == "vend_id"
    assert gap.evidence_claim_ids == ("C-1", "C-2")
    root_cause = _field_gap_root_cause("loader", gap, MaskSession())
    assert "probable schema/data-contract issue" in root_cause
    assert "vendor_id" in root_cause and "vend_id" in root_cause

    confirmed = CausalAssessment(
        classification="CONFIRMED_CAUSE",
        rationale="initial structural assessment",
        counterfactual=CounterfactualAssessment(
            status="NOT_TESTABLE",
            rationale="no healthy baseline",
        ),
        eligible_for_remediation=True,
    )
    guarded = _downgrade_field_gap_assessment(confirmed, gap, "H-001")
    assert guarded.classification == "PROBABLE_CAUSE"
    assert guarded.eligible_for_remediation is False
    assert guarded.root_cause_claim_ids == ["C-1", "C-2"]

    verification = VerificationReport(
        root_cause_verified=True,
        verified_claims=tuple(verified),
        causal_assessment=guarded,
    )
    triage = TriageResult(
        is_real_incident=True,
        real_vs_false_reason="field error observed",
        failure_domain="schema_or_data_contract_change",
        severity="high",
        severity_justification="explicit error evidence",
        first_affected_component="loader",
    )
    assert build_recommendation(triage, verification, None) is None


def test_change_citing_the_missing_field_is_not_downgraded_by_field_guard() -> None:
    error_claim, header_claim, _, by_id = _field_error_fixture()
    related_evidence = Evidence(
        id="E-004",
        source="git",
        kind="git_commit",
        content="-vendor_id\n+vend_id",
    )
    related_change = Claim(
        id="C-4",
        statement="Change maps the missing field to the source field",
        quote=related_evidence.content,
        evidence_ids=[related_evidence.id],
    )
    by_id[related_evidence.id] = related_evidence

    gap = _field_cause_gap(
        error_claim,
        [related_change],
        [error_claim, header_claim, related_change],
        by_id,
    )

    assert gap is None


def test_schema_scenario_unrelated_retry_change_is_not_confirmed(tmp_path: Path) -> None:
    bundle = generate_scenario("schema_change_dev", output_dir=tmp_path / "schema")
    model = GovernedClient(
        _ScriptedModel(),
        MaskSession(),
        config=GovernedConfig(),
        budget=LLMBudget(max_calls=30),
    )
    config = {
        "provider": "ollama",
        "model": "scripted-field-guard",
        "num_ctx": 8192,
        "triage_context_token_budget": 5000,
        "seed": 0,
    }

    package, _, diag_bundle, _ = run_pipeline(
        bundle,
        config,
        repo_root=Path(__file__).resolve().parent.parent,
        client_override=model,
    )

    assert package.diagnosis.causal_assessment.classification == "PROBABLE_CAUSE"
    assert package.diagnosis.causal_assessment.eligible_for_remediation is False
    assert package.recommendation is None
    assert "probable schema/data-contract issue" in package.diagnosis.root_cause
    assert "max_retries" not in package.diagnosis.root_cause
    assert "verified change evidence linking required field" in " ".join(package.diagnosis.missing_evidence)
    assert diag_bundle.verification.causal_assessment.classification == "PROBABLE_CAUSE"
