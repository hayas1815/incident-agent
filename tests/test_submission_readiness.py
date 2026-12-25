from __future__ import annotations

import ast
from pathlib import Path

from agent.build_submission import build_submission

ROOT = Path(__file__).resolve().parent.parent


def test_submission_no_placeholder_design(tmp_path: Path) -> None:
    out = build_submission(repo_root=ROOT, out_dir=tmp_path / "submission")
    design = out / "docs" / "DESIGN_DOC.md"
    assert design.is_file()
    text = design.read_text(encoding="utf-8")
    assert "Placeholder" not in text
    assert "to be finalized" not in text.lower()


def test_round2_docs_and_readme_are_not_level1_only() -> None:
    for path in (ROOT / "README.md", ROOT / "docs" / "DESIGN_DOC.md", ROOT / "submission" / "README_SUBMISSION.md"):
        text = path.read_text(encoding="utf-8")
        assert "Level 2" in text or "Level 1 + Level 2" in text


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
