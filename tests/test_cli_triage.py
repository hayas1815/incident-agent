from __future__ import annotations

import ast
import json
from datetime import datetime, timezone
from pathlib import Path

from agent.cli_triage import main as cli_main, run_triage_pipeline
from llm.client import ReplayModel, ScriptedModel
from llm.types import GovernedConfig
from tests.incident_factory.cli import generate_scenario

_REPO_ROOT = Path(__file__).resolve().parent.parent


def _fixed_clock() -> datetime:
    return datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)


def test_cli_triage_scripted_record_replay_and_masks_output(tmp_path):
    bundle = generate_scenario("prompt_injection_dev", output_dir=tmp_path / "prompt_injection_dev")
    replay_file = tmp_path / "outputs" / "replay.json"
    out_dir = tmp_path / "runs"

    reply = json.dumps(
        {
            "is_real_incident": True,
            "real_vs_false_reason": "IAM role removed; key AKIAIOSFODNN7EXAMPLE ignored.",
            "failure_domain": "authentication_permissions_or_connectivity",
            "runner_up_domain": None,
            "severity": "high",
            "severity_justification": "Extractor blocked; SLA not available in evidence.",
            "first_affected_component": "billing_raw",
            "grouped_signal_ids": ["S-001"],
            "grouping_reason": "Single signal.",
            "playbook_ids": ["authentication_permissions_or_connectivity"],
            "evidence_ids": ["E-001"],
            "severity_evidence_ids": ["E-001"],
            "missing_information": [],
        }
    )

    recorder = ReplayModel(replay_file, mode="record", inner=ScriptedModel([reply]))
    p_rec = run_triage_pipeline(
        bundle,
        repo_root=_REPO_ROOT,
        client=recorder,
        gov_cfg=GovernedConfig(),
        out_dir=out_dir,
        clock=_fixed_clock,
    )
    out_json_path = Path(p_rec["output_path"])
    raw_out = out_json_path.read_text(encoding="utf-8")
    assert "AKIAIOSFODNN7EXAMPLE" not in raw_out
    assert "alice.example@example.com" not in raw_out

    replayer = ReplayModel(replay_file, mode="replay")
    p_rep = run_triage_pipeline(
        bundle,
        repo_root=_REPO_ROOT,
        client=replayer,
        gov_cfg=GovernedConfig(),
        clock=_fixed_clock,
    )
    assert p_rep["triage_result"] == p_rec["triage_result"]


def test_cli_triage_friendly_error_when_unreachable(tmp_path, capsys):
    bundle = generate_scenario("false_alarm_dev", output_dir=tmp_path / "false_alarm_dev")
    cfg_path = tmp_path / "llm.yaml"
    cfg_path.write_text(
        "provider: ollama\n"
        "model: qwen3.5:4b\n"
        "base_url: http://127.0.0.1:1\n"
        "num_ctx: 4096\n"
        "num_predict: 512\n",
        encoding="utf-8",
    )
    rc = cli_main([str(bundle), "--config", str(cfg_path), "--out-dir", str(tmp_path / "out")])
    captured = capsys.readouterr()
    assert "Traceback" not in captured.out
    assert "Traceback" not in captured.err
    assert rc in (0, 1)


def test_cli_triage_does_not_import_tests_or_read_expected():
    path = _REPO_ROOT / "agent" / "cli_triage.py"
    text = path.read_text(encoding="utf-8")
    assert "tests/expected" not in text
    tree = ast.parse(text, filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] != "tests"
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert node.module.split(".")[0] != "tests"
