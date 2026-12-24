"""Tests for Step 10e multi-claim builder and code-assembled root-cause statement."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from agent.run import run_pipeline
from llm.client import GovernedClient
from llm.types import GovernedConfig, LLMBudget, ModelRequest, ModelResponse
from safety.masker import MaskSession
from tests.incident_factory.cli import generate_scenario

_REPO_ROOT = Path(__file__).resolve().parent.parent


class _Scripted:
    is_offline = True
    model_id = "scripted-10e"
    model_version = "1.0"
    endpoint_host: str | None = None

    def __init__(self, fn):
        self._fn = fn

    def complete(self, req: ModelRequest) -> ModelResponse:
        return ModelResponse(
            text=json.dumps(self._fn(req)),
            parsed=None,
            input_tokens=30,
            output_tokens=15,
            model_id=self.model_id,
            model_version=self.model_version,
            latency_seconds=0.0,
            prompt_hash="h10e",
        )


def _cfg() -> dict[str, Any]:
    return {
        "provider": "ollama",
        "model": "scripted-10e",
        "num_ctx": 8192,
        "triage_context_token_budget": 5000,
        "seed": 0,
    }


def test_10e_sql_error_dev_root_cause_has_type_mismatch_and_diff_lines(tmp_path: Path) -> None:
    bundle = generate_scenario("sql_error_dev", output_dir=tmp_path / "sql_error_dev")

    def handler(req: ModelRequest):
        if req.purpose == "triage":
            return {
                "is_real_incident": True,
                "real_vs_false_reason": "export produced zero rows",
                "failure_domain": "sql_or_transformation_error",
                "runner_up_domain": None,
                "severity": "high",
                "severity_justification": "alert high",
                "first_affected_component": "stg_orders_sql",
                "evidence_ids": [],
                "severity_evidence_ids": [],
                "missing_information": [],
            }
        if req.purpose == "evaluate_hypothesis":
            if "H-001" in req.messages[0].content:
                return {
                    "verdict": "supports",
                    "evidence_id": "E-012",
                    "quote": "-JOIN dim_customers c ON CAST(o.customer_id AS STRING) = c.customer_code",
                    "reason": "commit modified join expression",
                }
            return {"verdict": "inconclusive", "evidence_id": None, "quote": None, "reason": "n/a"}
        return {
            "symptom": "Revenue mart export produced zero rows",
            "root_cause": "vague wording with no details",
            "summary": "summary",
            "missing_evidence": [],
        }

    gov = GovernedClient(_Scripted(handler), MaskSession(), config=GovernedConfig(), budget=LLMBudget(max_calls=20))
    pkg, _, _, _ = run_pipeline(bundle, _cfg(), repo_root=_REPO_ROOT, client_override=gov)
    assert len(pkg.diagnosis.claims) <= 6
    rc = pkg.diagnosis.root_cause or ""
    assert "INT64" in rc and "STRING" in rc
    assert "-JOIN" in rc
    assert "+JOIN" in rc


def test_10e_false_alarm_dev_has_maintenance_and_recovery_claims(tmp_path: Path) -> None:
    bundle = generate_scenario("false_alarm_dev", output_dir=tmp_path / "false_alarm_dev")

    def handler(req: ModelRequest):
        if req.purpose == "triage":
            import re

            # Cite the maintenance-window and healthy-recovery evidence IDs present in context.
            content = req.messages[0].content
            eids = []
            for m in re.finditer(r"id=\"(E-\d+)\"[^>]*>(.*?)</untrusted_data>", content, re.DOTALL):
                if any(k in m.group(2).lower() for k in ("maintenance", "scheduled", "healthy")):
                    eids.append(m.group(1))
            if not eids:
                eids = re.findall(r"\bE-\d+\b", content)[:3]
            return {
                "is_real_incident": False,
                "real_vs_false_reason": "scheduled maintenance window and healthy recovery",
                "failure_domain": "none",
                "runner_up_domain": None,
                "severity": "none",
                "severity_justification": "planned maintenance",
                "first_affected_component": "unknown",
                "evidence_ids": eids[:3],
                "severity_evidence_ids": [],
                "missing_information": [],
            }
        return {"symptom": "transient blip", "root_cause": None, "summary": "planned", "missing_evidence": []}

    gov = GovernedClient(_Scripted(handler), MaskSession(), config=GovernedConfig(), budget=LLMBudget(max_calls=10))
    pkg, _, _, _ = run_pipeline(bundle, _cfg(), repo_root=_REPO_ROOT, client_override=gov)
    assert pkg.incident.is_real_incident is False
    assert pkg.diagnosis.root_cause is None
    assert len(pkg.diagnosis.claims) >= 1
    blob = " ".join((c.quote or "") for c in pkg.diagnosis.claims).lower()
    assert "maintenance" in blob or "scheduled" in blob or "healthy" in blob or "200" in blob


def test_10e_weak_evidence_dev_has_symptom_claim_but_no_root_cause(tmp_path: Path) -> None:
    bundle = generate_scenario("weak_evidence_dev", output_dir=tmp_path / "weak_evidence_dev")

    def handler(req: ModelRequest):
        if req.purpose == "triage":
            return {
                "is_real_incident": True,
                "real_vs_false_reason": "lag reported",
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
        if req.purpose == "evaluate_hypothesis":
            return {"verdict": "inconclusive", "evidence_id": None, "quote": None, "reason": "insufficient"}
        return {"symptom": "Downstream publish lagged", "root_cause": None, "summary": "weak evidence", "missing_evidence": []}

    gov = GovernedClient(_Scripted(handler), MaskSession(), config=GovernedConfig(), budget=LLMBudget(max_calls=10))
    pkg, _, _, _ = run_pipeline(bundle, _cfg(), repo_root=_REPO_ROOT, client_override=gov)
    assert pkg.diagnosis.root_cause is None
    assert pkg.diagnosis.confidence.level == "low"
    assert len(pkg.diagnosis.claims) >= 1
