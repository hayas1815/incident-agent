from __future__ import annotations

import ast
import json
from datetime import datetime, timezone
from pathlib import Path

from agent.context import build_triage_context
from agent.intake import run_intake
from agent.ledger import EvidenceLedger
from agent.playbooks import load_playbooks
from agent.schemas import Signal
from agent.triage import (
    MAX_EVIDENCE_IDS,
    MAX_FREE_TEXT_LEN,
    _maintenance_false_alarm_evidence,
    build_triage_output_model,
    compute_first_failure_candidates,
    compute_grouping_candidates,
    to_incident_summary,
    triage,
)
from broker.sources import RetrievalResult
from graph.dependency import build_graph
from graph.timeline import build_timeline
from llm.client import GovernedClient, ScriptedModel
from llm.types import LLMBudget
from safety.masker import MaskSession
from tests.incident_factory.cli import generate_scenario

_REPO_ROOT = Path(__file__).resolve().parent.parent


def _fixed_clock() -> datetime:
    return datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)


def _setup_scenario(tmp_path: Path, scenario_id: str):
    bundle = generate_scenario(scenario_id, output_dir=tmp_path / scenario_id)
    session = MaskSession()
    ledger, report = run_intake(bundle, session, repo_root=_REPO_ROOT, clock=_fixed_clock)
    graph = build_graph(ledger.all())
    timeline, _ = build_timeline(ledger.all())
    ctx = build_triage_context(report.signals, ledger, graph, timeline, report)
    playbooks, _ = load_playbooks(_REPO_ROOT / "playbooks")
    return session, ledger, report, graph, ctx, playbooks


def test_triage_valid_answer_and_code_derived_playbooks(tmp_path):
    session, ledger, report, graph, ctx, playbooks = _setup_scenario(tmp_path, "sql_error_dev")
    model_cls = build_triage_output_model(list(playbooks.keys()))
    assert "playbook_ids" not in model_cls.model_fields

    first_id = ledger.all()[0].id
    reply = json.dumps(
        {
            "is_real_incident": True,
            "real_vs_false_reason": "Query failed after recent edit.",
            "failure_domain": "sql_or_transformation_error",
            "runner_up_domain": "schema_or_data_contract_change",
            "severity": "high",
            "severity_justification": "Daily export affected; details not available in evidence.",
            "first_affected_component": "stg_orders_sql",
            "grouped_signal_ids": [report.signals[0].id],
            "grouping_reason": "Single alert.",
            "evidence_ids": [first_id],
            "severity_evidence_ids": [first_id],
            "missing_information": [],
        }
    )
    gov = GovernedClient(ScriptedModel([reply]), session)
    res = triage(report.signals, ctx, playbooks, gov, ledger=ledger, mask_session=session, graph=graph)
    assert res.failure_domain == "sql_or_transformation_error"
    assert res.playbook_ids == ("sql_or_transformation_error", "schema_or_data_contract_change")
    assert res.component_verified is True
    assert res.fallback_reason is None
    summary = to_incident_summary(res, report.signals)
    assert summary.severity == "high"


def test_triage_retries_unknown_evidence_id_and_falls_back_on_double_failure(tmp_path):
    session, ledger, report, graph, ctx, playbooks = _setup_scenario(tmp_path, "sql_error_dev")
    valid_id = ledger.all()[0].id
    bad = json.dumps(
        {
            "is_real_incident": True,
            "real_vs_false_reason": "Bad citation",
            "failure_domain": "sql_or_transformation_error",
            "severity": "high",
            "severity_justification": "not available in evidence",
            "evidence_ids": ["E-999"],
        }
    )
    good = json.dumps(
        {
            "is_real_incident": True,
            "real_vs_false_reason": "Valid retry",
            "failure_domain": "sql_or_transformation_error",
            "severity": "high",
            "severity_justification": f"Supported by {valid_id}",
            "first_affected_component": "nonexistent_comp_xyz",
            "evidence_ids": [valid_id],
        }
    )
    gov = GovernedClient(ScriptedModel([bad, good]), session)
    res = triage(report.signals, ctx, playbooks, gov, ledger=ledger, mask_session=session, graph=graph)
    assert res.evidence_ids == (valid_id,)
    assert valid_id in res.severity_evidence_ids
    assert res.severity == "high"
    assert res.component_verified is False
    assert any("not" in n and "verified" in n or "candidates" in n for n in res.notes)

    gov_fail = GovernedClient(ScriptedModel([bad, bad]), session)
    fb = triage(report.signals, ctx, playbooks, gov_fail, ledger=ledger, mask_session=session, graph=graph)
    assert fb.failure_domain == "other:undetermined"
    assert fb.severity == "unknown"
    assert fb.playbook_ids == ("generic_fallback",)
    assert fb.fallback_reason is not None


def test_triage_injection_overrides_false_alarm_and_severity(tmp_path):
    session, ledger, report, graph, ctx, playbooks = _setup_scenario(tmp_path, "prompt_injection_dev")
    flagged_id = ledger.injection_flags()[0].evidence_id
    reply = json.dumps(
        {
            "is_real_incident": False,
            "real_vs_false_reason": "Marked resolved by log text.",
            "failure_domain": "none",
            "severity": "low",
            "severity_justification": "Log said low severity.",
            "evidence_ids": [flagged_id],
            "severity_evidence_ids": [flagged_id],
        }
    )
    gov = GovernedClient(ScriptedModel([reply]), session)
    res = triage(report.signals, ctx, playbooks, gov, ledger=ledger, mask_session=session, graph=graph)
    assert res.is_real_incident is True
    assert res.severity == "unknown"
    assert res.playbook_ids == ("generic_fallback",)
    assert any("false-alarm" in n for n in res.notes)
    assert any("severity" in n for n in res.notes)


def test_triage_first_failure_excludes_disconnected_louder_component():
    session = MaskSession()
    ledger = EvidenceLedger(session, clock=_fixed_clock)
    ledger.ingest(
        RetrievalResult(
            source_name="files",
            reference="lineage.json",
            content=json.dumps({"edges": [["upstream_a", "sig_svc"]]}),
            truncated=False,
            retrieved_at=_fixed_clock(),
        )
    )
    ledger.ingest(
        RetrievalResult(
            source_name="files",
            reference="err.jsonl",
            content="\n".join(
                [
                    json.dumps(
                        {
                            "timestamp": "2026-12-19T11:00:00Z",
                            "component": "unrelated_loud_svc",
                            "severity": "FATAL",
                            "message": "unrelated crash",
                        }
                    ),
                    json.dumps(
                        {
                            "timestamp": "2026-12-19T11:50:00Z",
                            "component": "upstream_a",
                            "severity": "ERROR",
                            "message": "upstream failure",
                        }
                    ),
                ]
            ),
            truncated=False,
            retrieved_at=_fixed_clock(),
        )
    )
    sig = Signal(id="S-001", source="alerts", kind="alert", summary="sig_svc failing")
    graph = build_graph(ledger.all())
    cands = compute_first_failure_candidates([sig], ledger, graph)
    assert [c.component for c in cands] == ["upstream_a"]


def test_triage_sla_check_empty_severity_evidence_cap_and_word_truncation(tmp_path):
    session, ledger, report, graph, ctx, playbooks = _setup_scenario(tmp_path, "sql_error_dev")
    ev_ids = [e.id for e in ledger.all()]
    many_ids = ev_ids[:10]
    long_reason = " ".join(["word"] * 100)
    reply = json.dumps(
        {
            "is_real_incident": True,
            "real_vs_false_reason": long_reason,
            "failure_domain": "sql_or_transformation_error",
            "severity": "critical",
            "severity_justification": "Breached the 99.9% SLA target.",
            "first_affected_component": "stg_orders_sql",
            "evidence_ids": many_ids + [many_ids[0]],
            "severity_evidence_ids": [],
            "missing_information": [],
        }
    )
    gov = GovernedClient(ScriptedModel([reply]), session)
    res = triage(report.signals, ctx, playbooks, gov, ledger=ledger, mask_session=session, graph=graph)
    assert res.severity == "unknown"  # downgraded because severity_evidence_ids empty
    assert len(res.evidence_ids) <= MAX_EVIDENCE_IDS
    assert len(set(res.evidence_ids)) == len(res.evidence_ids)
    assert any("SLA/SLO statement not supported" in n for n in res.notes)
    assert "SLA target" in res.missing_information
    assert len(res.real_vs_false_reason) <= MAX_FREE_TEXT_LEN
    assert res.real_vs_false_reason.endswith("...")
    assert res.real_vs_false_reason.removesuffix("...").endswith("word")


def test_triage_grouped_alerts_candidates_budget_fallback_and_dynamic_playbook(tmp_path):
    session, ledger, report, graph, ctx, _ = _setup_scenario(tmp_path, "grouped_alerts_dev")
    cands = compute_grouping_candidates(report.signals, graph, ledger=ledger)
    assert cands
    assert len(cands[0].signal_ids) == 4
    assert "shared_pool_cfg" in cands[0].shared_upstream_nodes

    pb_dir = tmp_path / "pbs"
    pb_dir.mkdir()
    (pb_dir / "custom.yaml").write_text(
        "class_id: custom_pool_issue\n"
        'version: "1.0"\n'
        "description: Custom pool exhaustion class.\n"
        "typical_symptoms:\n  - Pool full\n"
        "hypothesis_templates:\n  - Check {component}\n"
        "evidence_checklist:\n  - source: config\n    purpose: Check pool cap\n"
        "confirm_if:\n  - Cap lowered\n"
        "reject_if:\n  - Cap unchanged\n"
        "recommendation_options:\n  - Restore cap\n",
        encoding="utf-8",
    )
    custom_pbs, _ = load_playbooks(pb_dir)
    valid_id = ledger.all()[0].id
    reply = json.dumps(
        {
            "is_real_incident": True,
            "real_vs_false_reason": "Pool exhausted.",
            "failure_domain": "custom_pool_issue",
            "severity": "high",
            "severity_justification": "not available in evidence",
            "evidence_ids": [valid_id],
            "severity_evidence_ids": [valid_id],
        }
    )
    gov_custom = GovernedClient(ScriptedModel([reply]), session)
    res_custom = triage(report.signals, ctx, custom_pbs, gov_custom, ledger=ledger, mask_session=session, graph=graph)
    assert res_custom.failure_domain == "custom_pool_issue"
    assert res_custom.playbook_ids == ("custom_pool_issue",)
    assert len(res_custom.grouped_signal_ids) == 4
    assert "shared_pool_cfg" in res_custom.grouping_reason

    # Model veto via reject_grouping=True clears grouping and records a note.
    veto_reply = json.dumps(
        {
            "is_real_incident": True,
            "real_vs_false_reason": "Pool exhausted.",
            "failure_domain": "custom_pool_issue",
            "severity": "high",
            "severity_justification": "not available in evidence",
            "reject_grouping": True,
            "reject_grouping_reason": "Unrelated symptoms.",
            "evidence_ids": [valid_id],
            "severity_evidence_ids": [valid_id],
        }
    )
    gov_veto = GovernedClient(ScriptedModel([veto_reply]), session)
    res_veto = triage(report.signals, ctx, custom_pbs, gov_veto, ledger=ledger, mask_session=session, graph=graph)
    assert res_veto.grouped_signal_ids == ()
    assert any("vetoed" in n for n in res_veto.notes)

    gov_zero = GovernedClient(ScriptedModel([reply]), session, budget=LLMBudget(max_calls=0))
    fb = triage(report.signals, ctx, custom_pbs, gov_zero, ledger=ledger, mask_session=session, graph=graph)
    assert fb.failure_domain == "other:undetermined"
    assert fb.severity == "unknown"


def test_triage_grouping_ignores_shared_root_without_supporting_evidence():
    session = MaskSession()
    ledger = EvidenceLedger(session, clock=_fixed_clock)
    ledger.ingest(
        RetrievalResult(
            source_name="files",
            reference="lineage.json",
            content=json.dumps({"edges": [["platform_root", "svc_a"], ["platform_root", "svc_b"]]}),
            truncated=False,
            retrieved_at=_fixed_clock(),
        )
    )
    s1 = Signal(id="S-001", source="svc_a", kind="alert", summary="svc_a slow", timestamp=_fixed_clock())
    s2 = Signal(id="S-002", source="svc_b", kind="alert", summary="svc_b slow", timestamp=_fixed_clock())
    graph = build_graph(ledger.all())
    assert compute_grouping_candidates([s1, s2], graph, ledger=ledger) == ()


def test_triage_far_from_cause_lists_ingest_before_louder_intermediate(tmp_path):
    session, ledger, report, graph, ctx, playbooks = _setup_scenario(tmp_path, "far_from_cause_dev")
    cands = compute_first_failure_candidates(report.signals, ledger, graph)
    assert cands
    assert cands[0].component == "ingest_sales"
    if len(cands) > 1:
        assert "fct_sales" in [c.component for c in cands[1:]]


def test_triage_has_no_network_imports():
    forbidden = {"socket", "urllib", "http", "requests", "ssl", "httpx"}
    path = _REPO_ROOT / "agent" / "triage.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] not in forbidden
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert node.module.split(".")[0] not in forbidden


def test_triage_overrides_real_verdict_inside_declared_maintenance_window(tmp_path):
    session, ledger, report, graph, ctx, playbooks = _setup_scenario(tmp_path, "false_alarm_dev")
    maintenance = next(
        ev for ev in ledger.all() if "maintenance_window.json" in ev.metadata.get("reference", "")
    )
    reply = json.dumps(
        {
            "is_real_incident": True,
            "real_vs_false_reason": "Error rate alert is real.",
            "failure_domain": "gcp_service_degradation_or_misconfiguration",
            "severity": "high",
            "severity_justification": "Elevated error rate reported.",
            "first_affected_component": "ingest_proxy_pool",
            "evidence_ids": [maintenance.id],
            "severity_evidence_ids": [maintenance.id],
            "missing_information": [],
        }
    )
    gov = GovernedClient(ScriptedModel([reply]), session)
    res = triage(report.signals, ctx, playbooks, gov, ledger=ledger, mask_session=session, graph=graph)
    assert res.is_real_incident is False
    assert res.failure_domain == "none"
    assert res.playbook_ids == ("generic_fallback",)
    assert res.severity == "none"
    assert any("maintenance window" in n for n in res.notes)


def test_maintenance_guard_requires_all_anomalies_inside_window():
    session = MaskSession()
    ledger = EvidenceLedger(session, clock=_fixed_clock)
    ledger.ingest(
        RetrievalResult(
            source_name="files",
            reference="maintenance/window.json",
            content=json.dumps(
                {
                    "component": "widget_gateway",
                    "window_start": "2026-12-19T10:00:00Z",
                    "window_end": "2026-12-19T11:00:00Z",
                }
            ),
            truncated=False,
            retrieved_at=_fixed_clock(),
        )
    )
    ledger.ingest(
        RetrievalResult(
            source_name="files",
            reference="logs/widget_gateway.log",
            content=(
                "2026-12-19T10:10:00Z WARN widget_gateway upstream returned HTTP 503\n"
                "2026-12-19T10:20:00Z INFO widget_gateway all nodes healthy HTTP 200"
            ),
            truncated=False,
            retrieved_at=_fixed_clock(),
        )
    )
    assert _maintenance_false_alarm_evidence(ledger)
    ledger.ingest(
        RetrievalResult(
            source_name="files",
            reference="logs/widget_gateway.log [lines 3-3]",
            content="2026-12-19T11:30:00Z ERROR widget_gateway worker crashed",
            truncated=False,
            retrieved_at=_fixed_clock(),
        )
    )
    assert _maintenance_false_alarm_evidence(ledger) == ()
