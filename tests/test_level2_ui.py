from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from ui.level2_server import Handler, _page


def test_ui_page_shows_plain_language_and_no_mutation_copy(tmp_path: Path, monkeypatch) -> None:
    import ui.level2_server as server

    runs = tmp_path / "runs"
    sid = runs / "demo"
    sid.mkdir(parents=True)
    (sid / "package.json").write_text(json.dumps({
        "incident": {"id": "demo", "title": "Demo incident", "failure_domain": "sql"},
        "diagnosis": {"root_cause": "verified root cause", "confidence": {"level": "low", "score": 0.2}},
        "recommendation": {
            "status": "PROPOSED_NOT_APPLIED",
            "proposed_change": "restore prior revision",
            "risks": ["risk one"],
            "validation_plan": "bounded replay",
            "rollback": "restore prior revision",
            "evidence_ids": ["E-001"],
        },
        "approval_gate": {"decision": "PENDING"},
    }), encoding="utf-8")
    monkeypatch.setattr(server, "RUNS", runs)
    page = _page()
    assert "Evidence-grounded proposals" in page
    assert "PENDING" in page
    assert "PROPOSED_NOT_APPLIED" in page
    assert "No recommendation" not in page


def test_ui_review_record_is_displayed(tmp_path: Path, monkeypatch) -> None:
    # Test the rendering helper with a package and approval record in a temporary run tree.
    import ui.level2_server as server
    tmp_runs = tmp_path / "runs"
    sid = tmp_runs / "demo"
    sid.mkdir(parents=True)
    (sid / "package.json").write_text(json.dumps({
        "incident": {"id": "demo", "title": "Demo incident", "is_real_incident": True, "failure_domain": "sql"},
        "diagnosis": {"root_cause": "verified root cause"},
        "recommendation": {
            "proposed_change": "restore prior revision",
            "risks": ["risk one"],
            "validation_plan": "bounded replay",
            "rollback": "restore prior revision",
            "evidence_ids": ["E-001"],
        },
        "approval_gate": {"decision": "PENDING"},
    }), encoding="utf-8")
    (sid / "approval.json").write_text(json.dumps({
        "decision": "approve", "reviewer": "Asha", "notes": "validated in staging"
    }), encoding="utf-8")
    monkeypatch.setattr(server, "RUNS", tmp_runs)
    page = server._page()
    assert "Review record" in page
    assert "approve" in page
    assert "Asha" in page


def test_ui_rejects_package_traversal_and_outside_paths(tmp_path: Path, monkeypatch) -> None:
    import ui.level2_server as server

    runs = tmp_path / "runs"
    runs.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    outside_pkg = outside / "package.json"
    outside_pkg.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(server, "RUNS", runs)
    for bad in ("../outside", "..", ".", "a/b", str(outside)):
        with pytest.raises((ValueError, FileNotFoundError)):
            server._resolve_package_id(bad)
    with pytest.raises(ValueError):
        server._resolve_package_path(outside_pkg)
