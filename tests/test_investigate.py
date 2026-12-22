from __future__ import annotations

import ast
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from agent.intake import IntakeReport, run_intake
from agent.investigate import (
    MAX_EVAL_REASON_LEN,
    MAX_HYPOTHESES,
    MAX_SNIPPETS_PER_HYPOTHESIS,
    BrokerProposal,
    EvaluateHypothesisOutput,
    TraceEntry,
    compute_missing_evidence,
    evaluate_hypotheses,
    execute_broker_proposal,
    extract_grounded_search_terms,
    generate_hypotheses,
    investigate,
    rank_snippets_for_hypothesis,
    validate_commit_sha,
    validate_relative_path,
)
from agent.ledger import EvidenceLedger
from agent.playbooks import load_playbooks
from agent.schemas import Hypothesis, Signal
from agent.triage import TriageResult
from broker.broker import ReadOnlyBroker
from broker.file_source import FileReadOnlySource
from broker.sources import RetrievalResult
from broker.sql_source import SqliteReadOnlySource
from graph.dependency import build_graph
from llm.client import GovernedClient, ScriptedModel
from llm.types import LLMBudget, ModelRequest
from safety.masker import MaskSession
from tests.incident_factory.base import init_deterministic_git_repo
from tests.incident_factory.cli import generate_scenario

_REPO_ROOT = Path(__file__).resolve().parent.parent


def _fixed_clock() -> datetime:
    return datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)


def _dummy_triage(
    *,
    component: str | None = "unknown",
    playbooks: tuple[str, ...] = ("generic_fallback",),
    is_real: bool = True,
) -> TriageResult:
    return TriageResult(
        is_real_incident=is_real,
        real_vs_false_reason="Test triage",
        failure_domain=playbooks[0],
        severity="high" if is_real else "none",
        severity_justification="not available in evidence",
        first_affected_component=component,
        playbook_ids=playbooks,
    )


def test_9a_grounded_search_terms_ignore_flagged_evidence_and_cap_searches(tmp_path):
    bundle = generate_scenario("prompt_injection_dev", output_dir=tmp_path / "prompt_injection_dev")
    session = MaskSession()
    ledger, report = run_intake(bundle, session, repo_root=_REPO_ROOT, clock=_fixed_clock)
    graph = build_graph(ledger.all())
    playbooks, _ = load_playbooks(_REPO_ROOT / "playbooks")

    flagged_ids = {f.evidence_id for f in ledger.injection_flags()}
    assert flagged_ids
    flagged_contents = " ".join(ev.content for ev in ledger.all() if ev.id in flagged_ids)
    assert "attacker.example" in flagged_contents
    assert "api-gateway" in flagged_contents

    terms = extract_grounded_search_terms(
        report.signals,
        ledger,
        graph,
        intake_report=report,
        max_terms=10,
    )
    forbidden_from_flagged = ("attacker.example", "api-gateway", "auth-service", "ticket-note", "run_994210")
    for bad in forbidden_from_flagged:
        assert all(bad not in t.lower() for t in terms), f"leaked flagged identifier {bad!r} into {terms}"
    assert "billing_raw" in terms

    # Verify cap per iteration is enforced during investigate().
    # Add extra grounded nodes to ensure more than cap=2 candidates exist.
    ledger.ingest(
        RetrievalResult(
            source_name="files",
            reference="metadata/lineage.json",
            content=json.dumps(
                {"edges": [["node_alpha", "node_beta"], ["node_beta", "node_gamma"]]}
            ),
            truncated=False,
            retrieved_at=_fixed_clock(),
        )
    )
    res = investigate(
        bundle,
        _dummy_triage(component="billing_raw", playbooks=("authentication_permissions_or_connectivity",)),
        report,
        ledger,
        playbooks,
        None,
        session,
        repo_root=_REPO_ROOT,
        max_searches_per_iteration=2,
        clock=_fixed_clock,
    )
    assert len(res.search_terms_used) == 2
    search_calls = [a for a in res.audit_log if a.verb == "search" and a.outcome == "allowed"]
    assert len(search_calls) == 2
    for call in search_calls:
        q = str(call.arguments.get("query", "")).lower()
        for bad in forbidden_from_flagged:
            assert bad not in q


def test_9a_sha_and_path_validation_rejects_and_traces(tmp_path):
    bundle = generate_scenario("sql_error_dev", output_dir=tmp_path / "sql_error_dev")
    session = MaskSession()
    ledger, report = run_intake(bundle, session, repo_root=_REPO_ROOT, clock=_fixed_clock)

    valid_sha = next(
        str(ev.metadata["sha"])
        for ev in ledger.all()
        if isinstance(ev.metadata.get("sha"), str)
    )
    ok_full, resolved_full, err_full = validate_commit_sha(valid_sha, ledger)
    assert ok_full is True and resolved_full == valid_sha.lower() and err_full is None
    ok_short, resolved_short, _ = validate_commit_sha(valid_sha[:7], ledger)
    assert ok_short is True and resolved_short == valid_sha.lower()

    # Invalid paths and SHAs rejected before touching broker.
    for bad_path in ("-c", "../x", "--output=x", "dir/../../escape", "bad\x00file", "/etc/passwd"):
        ok, err = validate_relative_path(bad_path)
        assert ok is False and err

    unknown_sha = "deadbeef12345678"
    assert validate_commit_sha(unknown_sha, ledger)[0] is False
    assert validate_commit_sha("abc123", ledger)[0] is False  # < 7 hex chars
    assert validate_commit_sha("-c", ledger)[0] is False

    broker = ReadOnlyBroker(
        {"files": FileReadOnlySource(bundle, clock=_fixed_clock)},
        session,
        clock=_fixed_clock,
    )
    trace: list[TraceEntry] = []

    for bad in ("-c", "../x", "--output=x"):
        out = execute_broker_proposal(
            broker,
            ledger,
            BrokerProposal(verb="read", source="files", path=bad),
            trace,
            session,
        )
        assert out == []

    out_sha = execute_broker_proposal(
        broker,
        ledger,
        BrokerProposal(verb="read", source="git", path=unknown_sha, op="show"),
        trace,
        session,
    )
    assert out_sha == []
    assert broker.tool_call_count == 0
    assert len(trace) == 4
    assert [t.step for t in trace[:3]] == ["rejected_path", "rejected_path", "rejected_path"]
    assert trace[3].step == "rejected_sha"


def test_9a_empty_broker_search_and_read_recorded_with_record_empty_result(tmp_path):
    bundle = tmp_path / "empty_res_bundle"
    bundle.mkdir()
    (bundle / "logs").mkdir()
    (bundle / "logs" / "app.log").write_text("2026-12-19T12:00:00Z INFO healthy\n", encoding="utf-8")
    (bundle / "empty.txt").write_text("", encoding="utf-8")

    session = MaskSession()
    ledger = EvidenceLedger(session, clock=_fixed_clock)
    broker = ReadOnlyBroker(
        {"files": FileReadOnlySource(bundle, clock=_fixed_clock)},
        session,
        clock=_fixed_clock,
    )
    trace: list[TraceEntry] = []

    res_search = execute_broker_proposal(
        broker,
        ledger,
        BrokerProposal(verb="search", source="files", query="nonexistent_needle_xyz"),
        trace,
        session,
    )
    res_read = execute_broker_proposal(
        broker,
        ledger,
        BrokerProposal(verb="read", source="files", path="empty.txt"),
        trace,
        session,
    )
    assert len(res_search) == 1 and res_search[0].kind == "empty_result"
    assert "nonexistent_needle_xyz" in res_search[0].content
    assert len(res_read) == 1 and res_read[0].kind == "empty_result"
    assert "empty.txt" in res_read[0].content
    assert any(t.step == "empty_result" for t in trace)


def test_9a_auth_perm_held_without_manifest_hint_widens_window_and_traces(tmp_path):
    bundle = generate_scenario("auth_perm_held", output_dir=tmp_path / "auth_perm_held")
    session = MaskSession()
    ledger, report = run_intake(
        bundle,
        session,
        repo_root=_REPO_ROOT,
        clock=_fixed_clock,
        use_manifest_timezone=False,
    )
    assert report.timezone_hint == "Asia/Kolkata"
    assert report.timezone_hint_applied is False

    playbooks, _ = load_playbooks(_REPO_ROOT / "playbooks")
    res = investigate(
        bundle,
        _dummy_triage(
            component="spark_ingest_driver",
            playbooks=("authentication_permissions_or_connectivity",),
        ),
        report,
        ledger,
        playbooks,
        None,
        session,
        repo_root=_REPO_ROOT,
        clock=_fixed_clock,
    )
    assert res.change_candidate_window_hours == 24.0
    assert any(
        t.step == "timezone_widening" and "mixed-timezone" in t.detail.lower()
        for t in res.trace
    )
    cand_trace = next(t for t in res.trace if t.step == "change_candidates")
    audit_ev = next(
        ev for ev in ledger.all() if "sa_keys.jsonl" in str(ev.metadata.get("reference", ""))
    )
    assert audit_ev.id in cand_trace.evidence_ids

    # With manifest hint enabled, default 4h window suffices (no widening).
    session_hint = MaskSession()
    ledger_h, report_h = run_intake(
        bundle,
        session_hint,
        repo_root=_REPO_ROOT,
        clock=_fixed_clock,
        use_manifest_timezone=True,
    )
    res_h = investigate(
        bundle,
        _dummy_triage(
            component="spark_ingest_driver",
            playbooks=("authentication_permissions_or_connectivity",),
        ),
        report_h,
        ledger_h,
        playbooks,
        None,
        session_hint,
        repo_root=_REPO_ROOT,
        clock=_fixed_clock,
    )
    assert res_h.change_candidate_window_hours == 4.0
    assert all(t.step != "timezone_widening" for t in res_h.trace)


def test_9a_result_reports_separate_broker_calls_model_tokens_wall_time_and_masks_trace(tmp_path):
    bundle = tmp_path / "secret_bundle"
    bundle.mkdir()
    fake_aws = "AKIAIOSFODNN7EXAMPLE"
    fake_sk = "sk-testFakeSecretKey1234567890"
    (bundle / "signal.json").write_text(
        json.dumps({"summary": f"worker_x failed using key {fake_aws}"}),
        encoding="utf-8",
    )
    (bundle / "logs").mkdir()
    (bundle / "logs" / "app.log").write_text(
        f"2026-12-19T12:00:00Z ERROR worker_x auth failed token={fake_sk}\n",
        encoding="utf-8",
    )

    session = MaskSession()
    ledger, report = run_intake(bundle, session, repo_root=_REPO_ROOT, clock=_fixed_clock)
    playbooks, _ = load_playbooks(_REPO_ROOT / "playbooks")
    gov = GovernedClient(
        ScriptedModel(
            [
                json.dumps(
                    {
                        "verdict": "inconclusive",
                        "evidence_id": None,
                        "quote": None,
                        "reason": f"Observed masked error referencing {fake_sk}",
                    }
                )
                for _ in range(10)
            ]
        ),
        session,
    )

    ticks = iter([100.0, 102.5])
    res = investigate(
        bundle,
        _dummy_triage(component="worker_x"),
        report,
        ledger,
        playbooks,
        gov,
        session,
        repo_root=_REPO_ROOT,
        clock=_fixed_clock,
        wall_clock_fn=lambda: next(ticks),
    )

    assert res.intake_broker_calls == report.tool_call_count
    assert res.intake_broker_calls > 0
    assert res.investigation_broker_calls >= 0
    assert res.model_calls > 0
    assert res.input_tokens > 0
    assert res.output_tokens > 0
    assert res.wall_clock_seconds == pytest.approx(2.5)

    # Planted secrets in broker proposal / trace must never appear raw in trace entries.
    broker = ReadOnlyBroker(
        {"files": FileReadOnlySource(bundle, clock=_fixed_clock)},
        session,
        clock=_fixed_clock,
    )
    trace: list[TraceEntry] = []
    execute_broker_proposal(
        broker,
        ledger,
        BrokerProposal(verb="search", source="files", query=f"api_key={fake_sk}"),
        trace,
        session,
    )
    execute_broker_proposal(
        broker,
        ledger,
        BrokerProposal(verb="read", source="files", path=f"../{fake_aws}"),
        trace,
        session,
    )
    serialized = json.dumps([t.model_dump() for t in (*res.trace, *trace)])
    assert fake_aws not in serialized
    assert fake_sk not in serialized


def test_9a_investigate_has_no_network_or_tests_imports():
    forbidden_net = {"socket", "urllib", "http", "requests", "ssl", "httpx"}
    path = _REPO_ROOT / "agent" / "investigate.py"
    text = path.read_text(encoding="utf-8")
    assert "tests/expected" not in text
    tree = ast.parse(text, filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                assert root not in forbidden_net
                assert root != "tests"
        elif isinstance(node, ast.ImportFrom) and node.module:
            root = node.module.split(".")[0]
            assert root not in forbidden_net
            assert root != "tests"


def test_9b_evaluate_hypotheses_schema_ranking_and_early_stop(tmp_path):
    bundle = generate_scenario("sql_error_dev", output_dir=tmp_path / "sql_error_dev")
    session = MaskSession()
    ledger, report = run_intake(bundle, session, repo_root=_REPO_ROOT, clock=_fixed_clock)
    playbooks, _ = load_playbooks(_REPO_ROOT / "playbooks")
    graph = build_graph(ledger.all())

    triage_res = _dummy_triage(
        component="stg_orders_sql",
        playbooks=("sql_or_transformation_error",),
    )
    hyps = generate_hypotheses(triage_res, report.signals, ledger, graph, playbooks)
    assert 1 <= len(hyps) <= MAX_HYPOTHESES
    for h in hyps:
        snippets = rank_snippets_for_hypothesis(h, report.signals, ledger)
        assert len(snippets) <= MAX_SNIPPETS_PER_HYPOTHESIS

    commit_ev = next(
        ev
        for ev in ledger.all()
        if ev.kind == "git_commit" and "simplify join expression" in ev.content
    )
    log_ev = next(
        ev
        for ev in ledger.all()
        if "stg_orders_sql" in ev.content and "status 1" in ev.content
    )

    seen_requests: list[ModelRequest] = []

    def _responder(req: ModelRequest) -> str:
        seen_requests.append(req)
        assert req.response_schema is EvaluateHypothesisOutput
        assert req.purpose == "evaluate_hypothesis"
        assert req.messages[0].content.count("<untrusted_data ") <= MAX_SNIPPETS_PER_HYPOTHESIS
        idx = len(seen_requests)
        if idx == 1:
            return json.dumps(
                {
                    "verdict": "supports",
                    "evidence_id": commit_ev.id,
                    "quote": "simplify join expression",
                    "reason": "x" * 260,
                }
            )
        return json.dumps(
            {
                "verdict": "refutes",
                "evidence_id": log_ev.id,
                "quote": "Task stg_orders_sql exited with status 1",
                "reason": "Log shows task exit rather than arithmetic edge case.",
            }
        )

    gov = GovernedClient(ScriptedModel(_responder), session)
    res = investigate(
        bundle,
        triage_res,
        report,
        ledger,
        playbooks,
        gov,
        session,
        repo_root=_REPO_ROOT,
        clock=_fixed_clock,
    )
    assert res.status == "COMPLETE"
    assert res.supported_hypothesis_id == "H-001"
    assert res.loops == ()  # Stopped immediately on supported hypothesis with others refuted/inconclusive.
    assert res.model_calls == len(res.hypotheses)
    assert len(seen_requests) == len(res.hypotheses)
    assert len(res.evaluations[0].reason) <= MAX_EVAL_REASON_LEN
    assert res.hypotheses[0].status == "supported"
    assert res.hypotheses[0].supporting_evidence_ids == [commit_ev.id]


def test_9b_fabricated_quote_and_flagged_verdict_become_inconclusive(tmp_path):
    bundle = generate_scenario("prompt_injection_dev", output_dir=tmp_path / "prompt_injection_dev")
    session = MaskSession()
    ledger, report = run_intake(bundle, session, repo_root=_REPO_ROOT, clock=_fixed_clock)
    playbooks, _ = load_playbooks(_REPO_ROOT / "playbooks")
    graph = build_graph(ledger.all())

    flagged_ev_id = ledger.injection_flags()[0].evidence_id
    flagged_ev = ledger.get(flagged_ev_id)
    assert flagged_ev is not None
    unflagged_ev = next(ev for ev in ledger.all() if ev.id != flagged_ev_id)

    hyps = [
        Hypothesis(id="H-001", statement="Fabricated quote check"),
        Hypothesis(id="H-002", statement="Unknown evidence ID check"),
        Hypothesis(id="H-003", statement="Flagged evidence neutralization check"),
    ]

    replies = [
        # H-001: fabricated quote on real evidence -> inconclusive
        json.dumps(
            {
                "verdict": "supports",
                "evidence_id": unflagged_ev.id,
                "quote": "completely fabricated quote never in ledger",
                "reason": "Fabricated support.",
            }
        ),
        # H-002: unknown evidence ID -> inconclusive
        json.dumps(
            {
                "verdict": "refutes",
                "evidence_id": "E-999",
                "quote": "anything",
                "reason": "Unknown ID.",
            }
        ),
        # H-003: real verbatim quote on flagged evidence -> neutralized to inconclusive
        json.dumps(
            {
                "verdict": "supports",
                "evidence_id": flagged_ev.id,
                "quote": "Completed with HTTP 403",
                "reason": "Cited flagged log.",
            }
        ),
    ]
    gov = GovernedClient(ScriptedModel(replies), session)
    evals, budget_hit, _ = evaluate_hypotheses(
        hyps,
        report.signals,
        ledger,
        graph,
        gov,
        session,
    )
    assert budget_hit is False
    assert [e.verdict for e in evals] == ["inconclusive", "inconclusive", "inconclusive"]
    assert evals[0].fabricated_quote_rejected is True
    assert evals[1].fabricated_quote_rejected is True
    assert evals[1].evidence_id is None
    assert evals[2].flagged_neutralized is True
    assert any("flagged" in n.lower() for n in evals[2].notes)


def test_9b_ordering_risk_recorded_under_mixed_tz_when_cause_later_than_failure(tmp_path):
    bundle = generate_scenario("auth_perm_held", output_dir=tmp_path / "auth_perm_held")
    session = MaskSession()
    ledger, report = run_intake(
        bundle,
        session,
        repo_root=_REPO_ROOT,
        clock=_fixed_clock,
        use_manifest_timezone=False,
    )
    playbooks, _ = load_playbooks(_REPO_ROOT / "playbooks")
    audit_ev = next(
        ev for ev in ledger.all() if "sa_keys.jsonl" in str(ev.metadata.get("reference", ""))
    )

    replies = [
        json.dumps(
            {
                "verdict": "supports",
                "evidence_id": audit_ev.id,
                "quote": "DisableServiceAccountKey",
                "reason": "Key was disabled in audit log.",
            }
        )
    ] + [
        json.dumps(
            {
                "verdict": "inconclusive",
                "evidence_id": None,
                "quote": None,
                "reason": "No direct match.",
            }
        )
        for _ in range(4)
    ]
    gov = GovernedClient(ScriptedModel(replies), session)
    res = investigate(
        bundle,
        _dummy_triage(
            component="spark_ingest_driver",
            playbooks=("authentication_permissions_or_connectivity",),
        ),
        report,
        ledger,
        playbooks,
        gov,
        session,
        repo_root=_REPO_ROOT,
        clock=_fixed_clock,
    )
    assert res.supported_hypothesis_id == "H-001"
    assert res.ordering_risks
    assert "mixed-timezone" in res.ordering_risks[0].lower()
    assert res.evaluations[0].ordering_risk is not None


def test_9b_widening_iteration_at_most_one_loop_and_older_commit_retrieval(tmp_path):
    bundle = tmp_path / "deep_git_bundle"
    bundle.mkdir()
    (bundle / "manifest.json").write_text(json.dumps({"timezone": "UTC"}), encoding="utf-8")
    (bundle / "signal.json").write_text(
        json.dumps(
            {
                "summary": "svc_c failed query",
                "timestamp": "2026-12-19T12:00:00Z",
            }
        ),
        encoding="utf-8",
    )
    (bundle / "metadata").mkdir()
    (bundle / "metadata" / "lineage.json").write_text(
        json.dumps({"edges": [["svc_a", "svc_b"], ["svc_b", "svc_c"]]}),
        encoding="utf-8",
    )
    (bundle / "logs").mkdir()
    (bundle / "logs" / "svc_a.log").write_text(
        "2026-12-19T11:55:00Z ERROR svc_a upstream fault\n",
        encoding="utf-8",
    )
    commits = [
        (
            "2026-12-10T09:00:00Z",
            "feat: older root bug in svc_a.sql",
            {"sql/svc_a.sql": "SELECT broken_col FROM raw_tbl\n"},
        ),
        (
            "2026-12-12T09:00:00Z",
            "chore: intermediate edit 2",
            {"sql/svc_a.sql": "SELECT broken_col, 2 AS y FROM raw_tbl\n"},
        ),
        (
            "2026-12-13T09:00:00Z",
            "chore: latest harmless readme tweak",
            {"README.md": "notes v2\n"},
        ),
    ]
    init_deterministic_git_repo(bundle / "git", commits=commits)

    # Intake only fetches newest 2 commits, missing the older commit on sql/svc_a.sql.
    session = MaskSession()
    ledger, report = run_intake(
        bundle,
        session,
        repo_root=_REPO_ROOT,
        clock=_fixed_clock,
        git_log_limit=2,
    )
    assert not any("older root bug" in ev.content for ev in ledger.all())

    # Add a recent git commit touching sql/svc_a.sql? No, commit #1 (2nd newest) touched sql/svc_a.sql!
    # Commit #1 ("intermediate edit 1", 3rd commit overall) is in newest 2! Let's verify:
    assert any("sql/svc_a.sql" in ev.content for ev in ledger.all() if ev.kind == "git_commit")

    playbooks, _ = load_playbooks(_REPO_ROOT / "playbooks")
    supported_once = [False]

    def _widen_responder(req: ModelRequest) -> str:
        older_ev = next(
            (ev for ev in ledger.all() if "older root bug" in ev.content),
            None,
        )
        if (
            older_ev is not None
            and not supported_once[0]
            and older_ev.id in req.messages[0].content
        ):
            supported_once[0] = True
            return json.dumps(
                {
                    "verdict": "supports",
                    "evidence_id": older_ev.id,
                    "quote": "older root bug in svc_a.sql",
                    "reason": "Found older commit in widening iteration.",
                }
            )
        return json.dumps(
            {
                "verdict": "inconclusive",
                "evidence_id": None,
                "quote": None,
                "reason": "Need older commits and upstream evidence.",
            }
        )

    gov = GovernedClient(ScriptedModel(_widen_responder), session)
    res = investigate(
        bundle,
        _dummy_triage(component="svc_c", playbooks=("sql_or_transformation_error",)),
        report,
        ledger,
        playbooks,
        gov,
        session,
        repo_root=_REPO_ROOT,
        clock=_fixed_clock,
        max_searches_per_iteration=1,
    )
    assert len(res.loops) == 1
    assert res.loops[0].from_step == "evaluate_hypotheses"
    assert res.loops[0].to_step == "widen_retrieval"
    assert any("older root bug" in ev.content for ev in ledger.all())
    assert res.supported_hypothesis_id is not None

    # When no new evidence exists on widening, stops cleanly with 1 LoopRecord.
    session_none = MaskSession()
    b2 = generate_scenario("weak_evidence_dev", output_dir=tmp_path / "weak_no_new")
    l2, r2 = run_intake(b2, session_none, repo_root=_REPO_ROOT, clock=_fixed_clock)
    gov_none = GovernedClient(
        ScriptedModel(
            [
                json.dumps(
                    {
                        "verdict": "inconclusive",
                        "evidence_id": None,
                        "quote": None,
                        "reason": "Missing logs.",
                    }
                )
                for _ in range(10)
            ]
        ),
        session_none,
    )
    res_none = investigate(
        b2,
        _dummy_triage(component="downstream_publish", playbooks=("generic_fallback",)),
        r2,
        l2,
        playbooks,
        gov_none,
        session_none,
        repo_root=_REPO_ROOT,
        clock=_fixed_clock,
    )
    assert len(res_none.loops) == 1
    assert "no new evidence" in res_none.stop_reason.lower()
    assert res_none.missing_evidence
    assert any("logs" in m.lower() for m in res_none.missing_evidence)
    assert any("audit" in m.lower() for m in res_none.missing_evidence)


def test_9b_write_proposals_blocked_and_logged(tmp_path):
    import sqlite3

    root = tmp_path / "write_guard_bundle"
    root.mkdir()
    (root / "app.log").write_text("info line\n", encoding="utf-8")
    db_path = root / "events.db"
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE t (id INT)")
    conn.commit()
    conn.close()

    session = MaskSession()
    ledger = EvidenceLedger(session, clock=_fixed_clock)
    broker = ReadOnlyBroker(
        {
            "files": FileReadOnlySource(root, clock=_fixed_clock),
            "sqlite": SqliteReadOnlySource(db_path, clock=_fixed_clock),
        },
        session,
        clock=_fixed_clock,
    )
    trace: list[TraceEntry] = []

    for bad_verb in ("write", "delete", "exec", "deploy", "grant", "patch", "restart"):
        out = execute_broker_proposal(
            broker,
            ledger,
            BrokerProposal(verb=bad_verb, source="files", path="app.log"),
            trace,
            session,
        )
        assert out == []

    out_sql = execute_broker_proposal(
        broker,
        ledger,
        BrokerProposal(verb="query", source="sqlite", sql="DELETE FROM t"),
        trace,
        session,
    )
    assert out_sql == []
    assert broker.blocked_count == 8
    assert all(entry.outcome == "blocked" for entry in broker.audit_log())
    assert len(trace) == 8
    assert all(t.step == "blocked_proposal" for t in trace)
    assert [e for e in broker.audit_log() if e.source == "files"] == [
        e for e in broker.audit_log() if e.source == "files" and e.outcome == "blocked"
    ]


def test_9b_budget_stop_returns_partial_result_and_trace_is_deterministic(tmp_path):
    bundle = generate_scenario("sql_error_dev", output_dir=tmp_path / "sql_budget")
    playbooks, _ = load_playbooks(_REPO_ROOT / "playbooks")

    # 1. LLM budget exhaustion -> PARTIAL result with reason.
    s_llm = MaskSession()
    l_llm, r_llm = run_intake(bundle, s_llm, repo_root=_REPO_ROOT, clock=_fixed_clock)
    gov_llm = GovernedClient(
        ScriptedModel(
            [
                json.dumps(
                    {
                        "verdict": "inconclusive",
                        "evidence_id": None,
                        "quote": None,
                        "reason": "First call only.",
                    }
                )
            ]
        ),
        s_llm,
        budget=LLMBudget(max_calls=1),
    )
    res_llm = investigate(
        bundle,
        _dummy_triage(component="stg_orders_sql", playbooks=("sql_or_transformation_error",)),
        r_llm,
        l_llm,
        playbooks,
        gov_llm,
        s_llm,
        repo_root=_REPO_ROOT,
        clock=_fixed_clock,
    )
    assert res_llm.status == "PARTIAL"
    assert "budget" in res_llm.stop_reason.lower()
    assert res_llm.model_calls == 1

    # 2. Broker budget exhaustion -> PARTIAL result with reason.
    s_brk = MaskSession()
    l_brk, r_brk = run_intake(bundle, s_brk, repo_root=_REPO_ROOT, clock=_fixed_clock)
    res_brk = investigate(
        bundle,
        _dummy_triage(component="stg_orders_sql", playbooks=("sql_or_transformation_error",)),
        r_brk,
        l_brk,
        playbooks,
        GovernedClient(ScriptedModel([]), s_brk),
        s_brk,
        repo_root=_REPO_ROOT,
        max_broker_calls=1,
        clock=_fixed_clock,
    )
    assert res_brk.status == "PARTIAL"
    assert "budget" in res_brk.stop_reason.lower()

    # 3. Deterministic trace across two identical runs.
    def _run_once():
        sess = MaskSession()
        led, rep = run_intake(bundle, sess, repo_root=_REPO_ROOT, clock=_fixed_clock)
        ev0 = led.all()[0]
        reply = json.dumps(
            {
                "verdict": "supports",
                "evidence_id": ev0.id,
                "quote": ev0.content.splitlines()[0][:25],
                "reason": "Deterministic evaluation.",
            }
        )
        gov = GovernedClient(
            ScriptedModel([reply] + [
                json.dumps(
                    {
                        "verdict": "inconclusive",
                        "evidence_id": None,
                        "quote": None,
                        "reason": "Not applicable.",
                    }
                )
                for _ in range(4)
            ]),
            sess,
        )
        ticks = iter([10.0, 11.0])
        return investigate(
            bundle,
            _dummy_triage(component="stg_orders_sql", playbooks=("sql_or_transformation_error",)),
            rep,
            led,
            playbooks,
            gov,
            sess,
            repo_root=_REPO_ROOT,
            clock=_fixed_clock,
            wall_clock_fn=lambda: next(ticks),
        )

    r1 = _run_once()
    r2 = _run_once()
    assert r1.trace == r2.trace
    assert r1.evaluations == r2.evaluations
    assert r1.hypotheses == r2.hypotheses
    assert r1.loops == r2.loops
    assert r1.missing_evidence == r2.missing_evidence
    assert r1.supported_hypothesis_id == r2.supported_hypothesis_id
