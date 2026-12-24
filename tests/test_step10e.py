"""Tests for Step 10e: reserved snippet slots in rank_snippets_for_hypothesis."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from agent.intake import run_intake
from agent.investigate import (
    MAX_SNIPPETS_PER_HYPOTHESIS,
    _slice_commit_hunks_for_component,
    generate_hypotheses,
    rank_snippets_for_hypothesis,
)
from agent.ledger import EvidenceLedger
from agent.playbooks import load_playbooks
from agent.schemas import Hypothesis, Signal
from agent.triage import TriageResult
from broker.sources import RetrievalResult
from graph.dependency import build_graph
from safety.masker import MaskSession
from tests.incident_factory.cli import generate_scenario

_REPO_ROOT = Path(__file__).resolve().parent.parent
_T0 = datetime(2026, 12, 18, 6, 0, 0, tzinfo=timezone.utc)


def test_10e_far_from_cause_dev_h001_reserves_e008_and_caps_at_six(tmp_path: Path) -> None:
    bundle = generate_scenario("far_from_cause_dev", output_dir=tmp_path / "far_from_cause_dev")
    ledger, report = run_intake(bundle, MaskSession(), repo_root=_REPO_ROOT)
    graph = build_graph(ledger.all())
    playbooks, _ = load_playbooks(_REPO_ROOT / "playbooks")
    triage_res = TriageResult(
        is_real_incident=True,
        real_vs_false_reason="empty report",
        failure_domain="sql_or_transformation_error",
        severity="high",
        severity_justification="alert",
        first_affected_component="bi_export",
        playbook_ids=("sql_or_transformation_error",),
    )
    hyps = generate_hypotheses(triage_res, report.signals, ledger, graph, playbooks)
    h1 = hyps[0]
    assert h1.id == "H-001"
    change_ids = {ev.id for ev in ledger.all() if ev.kind == "git_commit"}
    assert "E-008" in change_ids

    snips = rank_snippets_for_hypothesis(
        h1,
        report.signals,
        ledger,
        graph=graph,
        change_candidate_ids=change_ids,
    )
    assert len(snips) <= MAX_SNIPPETS_PER_HYPOTHESIS
    assert snips[0].id == "E-008"


def test_10e_generic_template_gets_no_reserved_slot() -> None:
    session = MaskSession()
    ledger = EvidenceLedger(session, clock=lambda: _T0)
    # Earlier commit unrelated to generic template.
    ledger.ingest(
        RetrievalResult(
            source_name="git",
            reference="git:show:abc",
            content="diff --git a/sql/worker_a.sql b/sql/worker_a.sql\n+SELECT 1",
            truncated=False,
            retrieved_at=_T0,
        )
    )
    # Log matching the signal directly should outrank the commit when no slot is reserved.
    ledger.ingest(
        RetrievalResult(
            source_name="logs",
            reference="logs/alert.log",
            content="2026-12-18T06:05:00Z ERROR billing_report zero rows returned",
            truncated=False,
            retrieved_at=_T0,
        )
    )
    sig = Signal(
        id="S-001",
        source="alerts",
        kind="alert",
        summary="billing_report zero rows returned",
        timestamp=_T0,
    )
    generic_hyp = Hypothesis(
        id="H-002",
        statement="Edge-case input values triggered an unguarded arithmetic or type error in billing_report",
        status="open",
    )
    snips = rank_snippets_for_hypothesis(
        generic_hyp,
        [sig],
        ledger,
        change_candidate_ids={"E-001"},
    )
    assert len(snips) == 2
    assert snips[0].id == "E-002"


def test_10e_large_commit_diff_sliced_to_matching_component_hunks() -> None:
    session = MaskSession()
    ledger = EvidenceLedger(session, clock=lambda: _T0)
    big_other = "\n".join(f"+other_line_{i} = 'padding_value_{i}'" for i in range(120))
    content = (
        "commit 1234567890abcdef1234567890abcdef12345678\n"
        "Author: Dev <dev@example.iam.gserviceaccount.com>\n\n"
        "    multi-file update\n\n"
        f"diff --git a/other/noise.sql b/other/noise.sql\n{big_other}\n"
        "diff --git a/sql/target_job.sql b/sql/target_job.sql\n"
        "-WHERE partition_date IS NOT NULL\n"
        "+WHERE 1=1\n"
    )
    ev = ledger.ingest(
        RetrievalResult(
            source_name="git",
            reference="git:show:1234567890",
            content=content,
            truncated=False,
            retrieved_at=_T0,
        )
    )[0]
    sliced = _slice_commit_hunks_for_component(ev, "target_job", max_chars=200)
    assert "sql/target_job.sql" in sliced.content
    assert "other/noise.sql" not in sliced.content
    assert len(sliced.content) < len(ev.content)
    assert sliced.id == ev.id
