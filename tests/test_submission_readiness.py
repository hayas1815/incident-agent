from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from agent.build_submission import build_submission

ROOT = Path(__file__).resolve().parent.parent

_SUBMISSION_OUTPUTS = ROOT / "submission" / "generated_outputs"
_SUBMISSION_README = ROOT / "submission" / "README_SUBMISSION.md"


def _submission_outputs_available() -> bool:
    return _SUBMISSION_OUTPUTS.is_dir() and any(
        p.is_file() for p in _SUBMISSION_OUTPUTS.glob("*/package.json")
    )


def test_submission_no_placeholder_design(tmp_path: Path) -> None:
    out = build_submission(repo_root=ROOT, out_dir=tmp_path / "submission")
    design = out / "docs" / "DESIGN_DOC.md"
    assert design.is_file()
    text = design.read_text(encoding="utf-8")
    assert "Placeholder" not in text
    assert "to be finalized" not in text.lower()
    for doc in ("LEVEL2_DESIGN.md", "TEAMMATE_GUIDE.md", "SUBMISSION_READINESS.md", "OUTPUT_SCHEMA.md"):
        assert (out / "docs" / doc).is_file(), f"submission build omitted docs/{doc}"


@pytest.mark.skipif(not _SUBMISSION_README.is_file(), reason="submission/README_SUBMISSION.md not present")
def test_round2_docs_and_readme_are_not_level1_only() -> None:
    for path in (ROOT / "README.md", ROOT / "docs" / "DESIGN_DOC.md", ROOT / "submission" / "README_SUBMISSION.md"):
        text = path.read_text(encoding="utf-8")
        assert "Level 2" in text or "Level 1 + Level 2" in text


@pytest.mark.skipif(not _submission_outputs_available(), reason="submission/generated_outputs not present")
def test_submission_package_and_trace_verification_are_consistent() -> None:
    outputs = _SUBMISSION_OUTPUTS
    package_files = sorted(outputs.glob("*/package.json"))
    assert package_files
    for package_path in package_files:
        pkg = json.loads(package_path.read_text(encoding="utf-8"))
        trace = json.loads(package_path.with_name("trace.json").read_text(encoding="utf-8"))
        verified = bool(trace.get("verification", {}).get("root_cause_verified"))
        has_root_cause = pkg.get("diagnosis", {}).get("root_cause") is not None
        assert has_root_cause == verified, (
            f"{package_path.parent.name}: root_cause present={has_root_cause}, verifier={verified}"
        )
        rec = pkg.get("recommendation")
        if rec is not None:
            assert verified, f"{package_path.parent.name}: recommendation without verified root cause"
            assert rec.get("status") == "PROPOSED_NOT_APPLIED"
        assert pkg.get("approval_gate", {}).get("decision") == "PENDING"


@pytest.mark.skipif(not _submission_outputs_available(), reason="submission/generated_outputs not present")
def test_submission_outputs_score_against_expected_answers() -> None:
    from agent.schemas import Package
    from tests.scoring.expected_schema import ExpectedAnswer
    from tests.scoring.score import score

    outputs = _SUBMISSION_OUTPUTS
    package_files = sorted(outputs.glob("*/package.json"))
    assert len(package_files) == 13, f"expected 13 scenario packages, found {len(package_files)}"
    for package_path in package_files:
        pkg = Package.model_validate_json(package_path.read_text(encoding="utf-8"))
        expected = ExpectedAnswer.model_validate_json(
            (ROOT / "tests" / "expected" / f"{package_path.parent.name}.json").read_text(encoding="utf-8")
        )
        report = score(pkg, expected)
        failed = [f"{c.name}: {c.reason}" for c in report.checks if not c.passed]
        assert report.all_passed, f"{package_path.parent.name}: {failed}"
        if not pkg.incident.is_real_incident:
            assert pkg.recommendation is None


def test_makefile_submission_and_setup_contract() -> None:
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    assert "requirements.lock" in makefile
    assert "deliverables/finalize_submission.sh" in makefile


def test_ui_and_approval_modules_have_no_apply_command() -> None:
    for path in (ROOT / "agent" / "approval.py", ROOT / "agent" / "level2_cli.py", ROOT / "ui" / "level2_server.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        imports = [n for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))]
        forbidden_import_names = ("docker", "kubernetes")
        for node in imports:
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            else:
                names = [node.module or ""]
            for name in names:
                assert name not in forbidden_import_names, f"{path}: mutation-capable import {name}"
