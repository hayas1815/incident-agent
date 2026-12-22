from __future__ import annotations

import ast
import json
from datetime import datetime, timezone
from pathlib import Path

from agent.intake import run_intake
from safety.masker import MaskSession
from tests.incident_factory.cli import generate_scenario

_REPO_ROOT = Path(__file__).resolve().parent.parent


def _fixed_clock() -> datetime:
    return datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)


def test_intake_small_large_partial_and_determinism(tmp_path):
    bundle = tmp_path / "bundle"
    (bundle / "logs").mkdir(parents=True)
    (bundle / "logs" / "small.log").write_text(
        "2026-12-19T12:00:00Z INFO small file\n", encoding="utf-8"
    )
    (bundle / "logs" / "big.log").write_text(
        ("2026-12-19T12:00:00Z INFO line\n" * 4000), encoding="utf-8"
    )
    (bundle / "report.xlsx").write_bytes(b"PK\x03\x04fake")
    (bundle / "manifest.json").write_text(
        json.dumps({"timezone": "Asia/Kolkata"}), encoding="utf-8"
    )
    (bundle / "signal.json").write_text(
        json.dumps({"summary": "Latency elevated"}), encoding="utf-8"
    )

    l1, r1 = run_intake(bundle, MaskSession(), clock=_fixed_clock, max_file_bytes=4096)
    l2, r2 = run_intake(bundle, MaskSession(), clock=_fixed_clock, max_file_bytes=4096)

    assert [e.model_dump(mode="json") for e in l1.all()] == [
        e.model_dump(mode="json") for e in l2.all()
    ]
    assert r1.ingested_evidence_ids == r2.ingested_evidence_ids
    assert r1.timezone_hint == "Asia/Kolkata"
    assert r1.timezone_hint_applied is True
    assert r1.tool_call_count > 0
    assert len(r1.audit_log) == r1.tool_call_count
    assert any(d.path == "logs/big.log" and "partially read" in d.reason for d in r1.deferred)
    assert any(e.metadata.get("truncated_file") is True for e in l1.all())
    assert any(u.path == "report.xlsx" for u in r1.unparsed)


def test_intake_respects_total_cap_and_includes_git(tmp_path):
    bundle = generate_scenario("sql_error_dev", output_dir=tmp_path / "sql_error_dev")
    ledger, report = run_intake(
        bundle,
        MaskSession(),
        repo_root=_REPO_ROOT,
        clock=_fixed_clock,
    )
    assert ledger.all()
    assert report.git_repos
    assert any(e.kind == "git_commit" for e in ledger.all())
    assert report.total_bytes_ingested <= report.budget_total_bytes


def test_intake_has_no_network_imports():
    forbidden = {"socket", "urllib", "http", "requests", "ssl", "httpx"}
    path = _REPO_ROOT / "agent" / "intake.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] not in forbidden
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert node.module.split(".")[0] not in forbidden
