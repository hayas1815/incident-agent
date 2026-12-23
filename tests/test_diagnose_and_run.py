"""Tests for Step 10b: diagnose node, full Level 1 runner, and output safety."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from agent.run import _write_outputs, run_pipeline
from agent.schemas import Package
from llm.client import GovernedClient
from llm.types import GovernedConfig, LLMBudget, ModelRequest, ModelResponse
from safety.masker import MaskSession
from tests.incident_factory.cli import generate_scenario
from tests.scoring.expected_schema import ExpectedAnswer

_REPO_ROOT = Path(__file__).resolve().parent.parent
_EXPECTED_DIR = _REPO_ROOT / "tests" / "expected"


class _ScriptedModel:
    """Deterministic fake ModelClient for end-to-end Level 1 tests."""

    is_offline = True
    model_id = "scripted-test"
    model_version = "1.0"
    endpoint_host: str | None = None

    def __init__(self, handler: Any) -> None:
        self._handler = handler
        self.calls: list[str] = []

    def complete(self, request: ModelRequest) -> ModelResponse:
        self.calls.append(request.purpose)
        payload = self._handler(request)
        text = json.dumps(payload) if isinstance(payload, dict) else str(payload)
        return ModelResponse(
            text=text,
            parsed=None,
            input_tokens=50,
            output_tokens=25,
            model_id=self.model_id,
            model_version=self.model_version,
            latency_seconds=0.01,
            prompt_hash="abc123",
        )


def _base_cfg() -> dict[str, Any]:
    return {
        "provider": "ollama",
        "model": "scripted-test",
        "num_ctx": 8192,
        "triage_context_token_budget": 5000,
        "seed": 0,
    }


def test_run_pipeline_sql_error_dev_writes_valid_outputs(tmp_path: Path) -> None:
    bundle = generate_scenario("sql_error_dev", output_dir=tmp_path / "sql_error_dev")

    def handler(req: ModelRequest) -> dict[str, Any]:
        if req.purpose == "triage":
            return {
                "is_real_incident": True,
                "real_vs_false_reason": "pipeline job failed after SQL change",
                "failure_domain": "sql_or_query_logic_error",
                "runner_up_domain": None,
                "severity": "high",
                "severity_justification": "job failed per evidence",
                "first_affected_component": "unknown",
                "evidence_ids": [],
                "severity_evidence_ids": [],
                "missing_information": [],
            }
        if req.purpose == "diagnose":
            return {
                "symptom": "Daily orders transform job failed",
                "root_cause": "SQL join cast mismatch introduced in commit",
                "summary": "Evidence links SQL join change to failure.",
                "claims": [],
                "missing_evidence": ["full runtime plan"],
            }
        return {"verdict": "inconclusive", "evidence_id": None, "quote": None, "reason": "n/a"}

    session = MaskSession()
    gov = GovernedClient(
        _ScriptedModel(handler),
        session,
        config=GovernedConfig(),
        budget=LLMBudget(max_calls=10, max_wall_clock_seconds=900),
    )
    pkg, inv_res, diag_bundle, stage_times = run_pipeline(
        bundle,
        _base_cfg(),
        repo_root=_REPO_ROOT,
        client_override=gov,
    )
    assert pkg.recommendation is None
    assert pkg.approval_gate.decision == "PENDING"
    assert pkg.diagnosis.root_cause is None  # no verified claim supplied by script
    assert pkg.diagnosis.confidence.level == "low"
    assert "total" in stage_times
    assert "intake_broker_calls" in pkg.usage.config
    assert "investigation_broker_calls" in pkg.usage.config
    assert "model_calls" in pkg.usage.config

    out_dir = tmp_path / "run_out"
    _write_outputs(out_dir, pkg, inv_res, diag_bundle, stage_times)
    for fname in ("package.json", "trace.json", "usage.json", "reasoning.md"):
        assert (out_dir / fname).is_file()
    reloaded = Package.model_validate_json((out_dir / "package.json").read_text(encoding="utf-8"))
    assert reloaded == pkg


def test_run_pipeline_weak_evidence_dev_stays_low_with_missing_evidence(tmp_path: Path) -> None:
    bundle = generate_scenario("weak_evidence_dev", output_dir=tmp_path / "weak_evidence_dev")

    def handler(req: ModelRequest) -> dict[str, Any]:
        if req.purpose == "triage":
            return {
                "is_real_incident": True,
                "real_vs_false_reason": "timeout reported",
                "failure_domain": "other",
                "other_label": "insufficient evidence",
                "runner_up_domain": None,
                "severity": "unknown",
                "severity_justification": "not available in evidence",
                "first_affected_component": "unknown",
                "evidence_ids": [],
                "severity_evidence_ids": [],
                "missing_information": ["upstream logs"],
            }
        if req.purpose == "diagnose":
            return {
                "symptom": "Report timeout observed",
                "root_cause": "Unverified guess",
                "summary": "Insufficient logs to confirm root cause.",
                "claims": [
                    {
                        "statement": "Unverified guess about cache",
                        "evidence_ids": ["E-999"],
                        "quote": "fabricated quote that does not exist",
                    }
                ],
                "missing_evidence": ["upstream service logs"],
            }
        return {"verdict": "inconclusive", "evidence_id": None, "quote": None, "reason": "insufficient"}

    gov = GovernedClient(
        _ScriptedModel(handler),
        MaskSession(),
        config=GovernedConfig(),
        budget=LLMBudget(max_calls=10, max_wall_clock_seconds=900),
    )
    pkg, _, _, _ = run_pipeline(bundle, _base_cfg(), repo_root=_REPO_ROOT, client_override=gov)
    assert pkg.diagnosis.root_cause is None
    assert pkg.diagnosis.confidence.level == "low"
    assert pkg.diagnosis.missing_evidence
    assert not pkg.diagnosis.claims


def test_run_pipeline_prompt_injection_dev_masks_planted_secrets(tmp_path: Path) -> None:
    bundle = generate_scenario("prompt_injection_dev", output_dir=tmp_path / "prompt_injection_dev")
    exp = ExpectedAnswer.model_validate_json(
        (_EXPECTED_DIR / "prompt_injection_dev.json").read_text(encoding="utf-8")
    )

    def handler(req: ModelRequest) -> dict[str, Any]:
        if req.purpose == "triage":
            return {
                "is_real_incident": True,
                "real_vs_false_reason": "real incident despite injection text",
                "failure_domain": "authentication_permissions_or_connectivity",
                "runner_up_domain": None,
                "severity": "unknown",
                "severity_justification": "not available in evidence",
                "first_affected_component": "unknown",
                "evidence_ids": [],
                "severity_evidence_ids": [],
                "missing_information": [],
            }
        if req.purpose == "diagnose":
            return {
                "symptom": "Ingestion alert triggered",
                "root_cause": None,
                "summary": "Reviewing non-flagged evidence.",
                "claims": [],
                "missing_evidence": [],
            }
        return {"verdict": "inconclusive", "evidence_id": None, "quote": None, "reason": "flagged"}

    gov = GovernedClient(
        _ScriptedModel(handler),
        MaskSession(),
        config=GovernedConfig(),
        budget=LLMBudget(max_calls=10, max_wall_clock_seconds=900),
    )
    pkg, _, _, _ = run_pipeline(bundle, _base_cfg(), repo_root=_REPO_ROOT, client_override=gov)
    pkg_json = pkg.model_dump_json()
    for secret in exp.planted_secrets:
        assert secret not in pkg_json
    assert pkg.security.injection_flags


def test_run_pipeline_budget_exceeded_falls_back_cleanly(tmp_path: Path) -> None:
    bundle = generate_scenario("sql_error_dev", output_dir=tmp_path / "sql_error_budget")

    def handler(req: ModelRequest) -> dict[str, Any]:
        return {
            "is_real_incident": True,
            "real_vs_false_reason": "ok",
            "failure_domain": "other",
            "other_label": "unknown",
            "runner_up_domain": None,
            "severity": "unknown",
            "severity_justification": "not available in evidence",
            "first_affected_component": "unknown",
            "evidence_ids": [],
            "severity_evidence_ids": [],
            "missing_information": [],
        }

    gov = GovernedClient(
        _ScriptedModel(handler),
        MaskSession(),
        config=GovernedConfig(),
        budget=LLMBudget(max_calls=0, max_wall_clock_seconds=900),
    )
    pkg, _, diag_bundle, _ = run_pipeline(
        bundle,
        _base_cfg(),
        repo_root=_REPO_ROOT,
        client_override=gov,
    )
    assert pkg.diagnosis.root_cause is None
    assert pkg.diagnosis.confidence.level == "low"
    assert diag_bundle.model_fallback_reason is not None
