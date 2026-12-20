from __future__ import annotations

import ast
import json
from datetime import datetime, timezone
from pathlib import Path

from agent.context import build_triage_context
from agent.intake import run_intake
from agent.playbooks import load_playbooks
from agent.triage import compute_grouping_candidates, to_incident_summary, triage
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


def test_triage_valid_answer_and_incident_summary(tmp_path):
    session, ledger, report, graph, ctx, playbooks = _setup_scenario(tmp_path, "sql_error_dev")
    first_id = ledger.all()[0].id
    reply = json.dumps(
        {
            "is_real_incident": True,
            "real_vs_false_reason": "Query failed after recent edit.",
            "failure_domain": "sql_or_transformation_error",
            "runner_up_domain": None,
            "severity": "high",
            "severity_justification": "Daily export affected; SLA details not available in evidence.",
            "first_affected_component": "stg_orders_sql",
            "grouped_signal_ids": [report.signals[0].id],
            "grouping_reason": "Single alert.",
            "playbook_ids": ["sql_or_transformation_error"],
            "evidence_ids": [first_id],
            "severity_evidence_ids": [first_id],
            "missing_information": [],
        }
    )
    gov = GovernedClient(ScriptedModel([reply]), session)
    res = triage(report.signals, ctx, playbooks, gov, ledger=ledger, mask_session=session, graph=graph)
    assert res.failure_domain == "sql_or_transformation_error"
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
            "severity_justification": "not available in evidence",
            "first_affected_component": "nonexistent_comp_xyz",
            "evidence_ids": [valid_id],
        }
    )
    gov = GovernedClient(ScriptedModel([bad, good]), session)
    res = triage(report.signals, ctx, playbooks, gov, ledger=ledger, mask_session=session, graph=graph)
    assert res.evidence_ids == (valid_id,)
    assert res.component_verified is False
    assert any("not verified" in n for n in res.notes)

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
    assert any("false-alarm" in n for n in res.notes)
    assert any("severity" in n for n in res.notes)


def test_triage_grouped_alerts_candidates_budget_fallback_and_dynamic_playbook(tmp_path):
    session, ledger, report, graph, ctx, _ = _setup_scenario(tmp_path, "grouped_alerts_dev")
    cands = compute_grouping_candidates(report.signals, graph)
    assert cands
    assert len(cands[0].signal_ids) == 4
    assert "shared_pool_cfg" in cands[0].shared_upstream_nodes

    # Dynamic playbook in a temp dir is selectable without code changes.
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
            "playbook_ids": ["custom_pool_issue"],
            "evidence_ids": [valid_id],
        }
    )
    gov_custom = GovernedClient(ScriptedModel([reply]), session)
    res_custom = triage(report.signals, ctx, custom_pbs, gov_custom, ledger=ledger, mask_session=session, graph=graph)
    assert res_custom.failure_domain == "custom_pool_issue"

    # Budget exhaustion yields undetermined fallback.
    gov_zero = GovernedClient(ScriptedModel([reply]), session, budget=LLMBudget(max_calls=0))
    fb = triage(report.signals, ctx, custom_pbs, gov_zero, ledger=ledger, mask_session=session, graph=graph)
    assert fb.failure_domain == "other:undetermined"
    assert fb.severity == "unknown"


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
