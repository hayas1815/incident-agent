from __future__ import annotations

import json
from pathlib import Path

from tests.incident_factory.scenarios import SCENARIOS
from tests.scoring.expected_schema import ExpectedAnswer, RequiredEvidence
from tests.tools.check_scenarios import check_bundle_and_expected, check_scenarios

_EXPECTED_DIR = Path(__file__).resolve().parent / "expected"


def test_check_scenarios_passes_on_all_current_scenarios():
    ids = sorted(p.stem for p in _EXPECTED_DIR.glob("*.json") if p.stem in SCENARIOS)
    summaries = check_scenarios(ids)
    assert summaries
    for summary in summaries:
        assert not summary.has_fail, f"{summary.scenario_id} failed: {summary.statuses}"


def test_check_scenarios_fails_on_deliberately_bad_scenario(tmp_path):
    bad_bundle = tmp_path / "bad_bundle"
    (bad_bundle / "logs").mkdir(parents=True)
    (bad_bundle / "signal.json").write_text(
        json.dumps({"summary": "Service latency elevated"}), encoding="utf-8"
    )
    (bad_bundle / "logs" / "app.log").write_text(
        "2026-12-19T12:00:00Z ERROR optional decoy warning\n", encoding="utf-8"
    )
    bad_exp = ExpectedAnswer(
        scenario_id="bad_fake",
        is_real_incident=True,
        acceptable_failure_domains=["unknown"],
        root_cause_keywords=[["42", "xy"]],
        required_evidence=[
            RequiredEvidence(
                reference_hint="app.log",
                quote="quote that does not exist anywhere",
            )
        ],
    )
    summary = check_bundle_and_expected("bad_fake", bad_bundle, bad_exp)
    assert summary.statuses["weak_kw"] == "FAIL"
    assert summary.statuses["self_label"] == "FAIL"
    assert summary.statuses["reach"] == "FAIL"
    assert summary.has_fail is True
