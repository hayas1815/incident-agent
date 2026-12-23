"""Tests for Step 10c: hypothesis discrimination, code-built claims, and scoped penalties."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from agent.confidence import score_confidence
from agent.diagnose import diagnose
from agent.intake import run_intake
from agent.investigate import (
    HypothesisEvaluation,
    compute_missing_evidence,
    discriminate_hypotheses,
)
from agent.ledger import EvidenceLedger
from agent.playbooks import load_playbooks
from agent.run import run_pipeline
from agent.schemas import Hypothesis
from agent.triage import TriageResult
from agent.verifier import verify_claims
from broker.sources import RetrievalResult
from graph.dependency import build_graph
from llm.client import GovernedClient
from llm.types import GovernedConfig, LLMBudget, ModelRequest, ModelResponse
from safety.masker import MaskSession
from tests.incident_factory.cli import generate_scenario

_REPO_ROOT = Path(__file__).resolve().parent.parent
_T0 = datetime(2026, 12, 18, 6, 0, 0, tzinfo=timezone.utc)


class _Scripted:
    is_offline = True
    model_id = "scripted-10c"
    model_version = "1.0"
    endpoint_host: str | None = None

    def __init__(self, fn):
        self._fn = fn

    def complete(self, req: ModelRequest) -> ModelResponse:
        import json

        return ModelResponse(
            text=json.dumps(self._fn(req)),
            parsed=None,
            input_tokens=40,
            output_tokens=20,
            model_id=self.model_id,
            model_version=self.model_version,
            latency_seconds=0.01,
            prompt_hash="h10c",
        )


def test_10c_deduplicates_hypotheses_and_merges_evidence() -> None:
    session = MaskSession()
    ledger = EvidenceLedger(session, clock=lambda: _T0)
    ledger.ingest(
        RetrievalResult(
            source_name="git",
            reference="git:show:1",
            content="diff --git a/sql/stg_orders.sql b/sql/stg_orders.sql\n+JOIN dim_customers c ON o.customer_id = c.customer_code",
            truncated=False,
            retrieved_at=_T0,
        )
    )
    ledger.ingest(
        RetrievalResult(
            source_name="logs",
            reference="logs/stg_orders.log",
            content="2026-12-18T06:15:00Z ERROR stg_orders_sql failed",
            truncated=False,
            retrieved_at=_T0 + timedelta(minutes=15),
        )
    )
    graph = build_graph(ledger.all())
    hyps = [
        Hypothesis(id="H-001", statement="A recent edit modified a join in stg_orders_sql", status="open", supporting_evidence_ids=["E-001"]),
        Hypothesis(id="H-002", statement="A recent edit modified a join in stg_orders_sql", status="open", supporting_evidence_ids=["E-002"]),
    ]
    evals = [
        HypothesisEvaluation(hypothesis_id="H-001", statement=hyps[0].statement, verdict="supports", evidence_id="E-001", quote="+JOIN dim_customers c ON o.customer_id = c.customer_code"),
    ]
    final_hyps, _, scores, primary_id, _ = discriminate_hypotheses(
        hyps,
        evals,
        ledger,
        graph,
        first_affected_component="stg_orders_sql",
        change_candidate_ids={"E-001"},
    )
    assert len(final_hyps) == 1
    assert primary_id == "H-001"
    assert scores[0].is_primary is True
    assert scores[0].score >= 3


def test_10c_generic_template_cannot_be_supported_by_unrelated_log_chunk() -> None:
    session = MaskSession()
    ledger = EvidenceLedger(session, clock=lambda: _T0)
    ledger.ingest(
        RetrievalResult(
            source_name="logs",
            reference="logs/other_service.log",
            content="2026-12-18T06:01:00Z ERROR pubsub_relay deadline exceeded\n2026-12-18T06:02:00Z ERROR pubsub_relay retry",
            truncated=False,
            retrieved_at=_T0,
        )
    )
    graph = build_graph(ledger.all())
    hyp = Hypothesis(
        id="H-002",
        statement="Edge-case input values triggered an unguarded arithmetic or type error in stg_orders_sql",
        status="open",
    )
    evals = [
        HypothesisEvaluation(
            hypothesis_id="H-002",
            statement=hyp.statement,
            verdict="supports",
            evidence_id="E-001",
            quote="ERROR pubsub_relay deadline exceeded",
        )
    ]
    final_hyps, final_evals, _, primary_id, notes = discriminate_hypotheses(
        [hyp], evals, ledger, graph, first_affected_component="stg_orders_sql"
    )
    assert primary_id is None
    assert final_hyps[0].status == "open"
    assert final_evals[0].verdict == "inconclusive"
    assert any("generic template" in n for n in notes)


def test_10c_sql_error_dev_builds_verified_root_cause_and_corroborating_claims(tmp_path: Path) -> None:
    bundle = generate_scenario("sql_error_dev", output_dir=tmp_path / "sql_error_dev")

    def handler(req: ModelRequest):
        if req.purpose == "triage":
            return {
                "is_real_incident": True,
                "real_vs_false_reason": "daily revenue mart export failed",
                "failure_domain": "sql_or_transformation_error",
                "runner_up_domain": None,
                "severity": "high",
                "severity_justification": "high alert in evidence",
                "first_affected_component": "stg_orders_sql",
                "evidence_ids": [],
                "severity_evidence_ids": [],
                "missing_information": [],
            }
        if req.purpose == "evaluate_hypothesis":
            if "H-001" in req.messages[0].content or "H-003" in req.messages[0].content:
                return {
                    "verdict": "supports",
                    "evidence_id": "E-012",
                    "quote": "-JOIN dim_customers c ON CAST(o.customer_id AS STRING) = c.customer_code",
                    "reason": "commit modified join expression in stg_orders.sql",
                }
            return {
                "verdict": "supports",
                "evidence_id": "E-007",
                "quote": "No matching signature for operator = for argument types: INT64, STRING",
                "reason": "job error shows type mismatch",
            }
        if req.purpose == "diagnose":
            return {
                "symptom": "Revenue mart daily export produced zero rows",
                "root_cause": "Join cast removed in stg_orders_sql caused INT64/STRING mismatch",
                "summary": "Commit E-012 removed CAST in stg_orders_sql causing job error E-007.",
                "missing_evidence": [],
            }
        return {"verdict": "inconclusive", "evidence_id": None, "quote": None, "reason": "n/a"}

    gov = GovernedClient(
        _Scripted(handler),
        MaskSession(),
        config=GovernedConfig(),
        budget=LLMBudget(max_calls=20, max_wall_clock_seconds=900),
    )
    pkg, inv_res, diag_bundle, _ = run_pipeline(
        bundle,
        {"provider": "ollama", "model": "scripted-10c", "num_ctx": 8192, "triage_context_token_budget": 5000, "seed": 0},
        repo_root=_REPO_ROOT,
        client_override=gov,
    )
    assert inv_res.supported_hypothesis_id == "H-001"
    # H-003 (raw_orders_csv) cannot hijack stg_orders.sql commit E-012.
    h3 = next((h for h in pkg.investigation.hypotheses if h.id == "H-003"), None)
    assert h3 is None or h3.status != "supported"
    # Claims built by code and verified: commit diff + corroborating job error.
    assert len(pkg.diagnosis.claims) >= 2
    cited_ids = {eid for c in pkg.diagnosis.claims for eid in c.evidence_ids}
    assert "E-012" in cited_ids
    assert "E-007" in cited_ids
    assert pkg.diagnosis.root_cause is not None
    assert pkg.diagnosis.confidence.level in ("medium", "high")
    # Unrelated overlapping log chunk E-011 must NOT trigger root-chain penalty.
    assert not diag_bundle.verification.root_chain_ordering_risks
    # No generic imperative checklist text in missing_evidence.
    assert all("Check source columns for edge-case values" not in m for m in pkg.diagnosis.missing_evidence)


def test_10c_missing_evidence_wording_and_graph_warnings(tmp_path: Path) -> None:
    bundle = generate_scenario("sql_error_dev", output_dir=tmp_path / "sql_error_dev")
    session = MaskSession()
    ledger, report = run_intake(bundle, session, repo_root=_REPO_ROOT)
    graph = build_graph(ledger.all())
    playbooks, _ = load_playbooks(_REPO_ROOT / "playbooks")
    triage_res = TriageResult(
        is_real_incident=True,
        real_vs_false_reason="test",
        failure_domain="sql_or_transformation_error",
        severity="high",
        severity_justification="test",
        playbook_ids=("sql_or_transformation_error",),
    )
    missing = compute_missing_evidence(triage_res, playbooks, ledger, graph, intake_report=report)
    assert all("Check source columns for edge-case values" not in m for m in missing)
    for m in missing:
        assert m.startswith(("No ", "Unreachable ", "Truncated ", "Graph warning:"))
