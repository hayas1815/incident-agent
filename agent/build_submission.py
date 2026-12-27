"""Build clean submission/ archive without expected answers, .env, or secrets (Step 12).

Usage:
    python -m agent.build_submission [--out submission]
"""

from __future__ import annotations

import argparse
import shutil
import zipfile
from pathlib import Path

_FORBIDDEN_PARTS = frozenset({"expected", ".env"})


def _is_forbidden(path: Path) -> bool:
    name = path.name
    if name == ".env" or name.startswith(".env."):
        return True
    parts = path.parts
    if "tests" in parts and "expected" in parts:
        return True
    return False


def build_submission(
    *,
    repo_root: Path = Path("."),
    out_dir: Path = Path("submission"),
) -> Path:
    """Assemble ``submission/`` with sample_incidents.zip, generated_outputs/, and docs/."""
    # Rebuild generated content in place without deleting tracked hand-authored
    # submission documents (for example, compliance/judge materials).
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. sample_incidents.zip (bundles only; never expected answers or .env).
    incidents_dir = repo_root / "outputs" / "incidents"
    zip_path = out_dir / "sample_incidents.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        if incidents_dir.is_dir():
            for fp in sorted(incidents_dir.rglob("*")):
                if not fp.is_file():
                    continue
                rel = fp.relative_to(incidents_dir)
                if _is_forbidden(rel):
                    continue
                zf.write(fp, arcname=str(rel))

    # 2. generated_outputs/ (copy run folders if present).
    gen_dir = out_dir / "generated_outputs"
    gen_dir.mkdir(parents=True, exist_ok=True)
    runs_dir = repo_root / "outputs" / "runs"
    if runs_dir.is_dir():
        for rdir in sorted(p for p in runs_dir.iterdir() if p.is_dir()):
            dest = gen_dir / rdir.name
            dest.mkdir(parents=True, exist_ok=True)
            for fname in (
                "package.json",
                "package.html",
                "trace.json",
                "usage.json",
                "reasoning.md",
                "run_manifest.json",
                "integrity.json",
            ):
                src = rdir / fname
                if src.is_file():
                    shutil.copy2(src, dest / fname)

    # 3. docs/
    docs_out = out_dir / "docs"
    docs_out.mkdir(parents=True, exist_ok=True)
    doc_sources = [
        repo_root / "README.md",
        repo_root / "THIRD_PARTY.md",
        repo_root / "docs" / "OUTPUT_SCHEMA.md",
        repo_root / "docs" / "package.schema.json",
        repo_root / "docs" / "BUNDLE_FORMAT.md",
        repo_root / "docs" / "USAGE_DECLARATION.md",
        repo_root / "docs" / "DESIGN_DOC.md",
        repo_root / "docs" / "LEVEL2_DESIGN.md",
        repo_root / "docs" / "TEAMMATE_GUIDE.md",
        repo_root / "docs" / "SUBMISSION_READINESS.md",
        repo_root / "docs" / "ADD_A_FAILURE_CLASS.md",
        repo_root / "docs" / "RULES.MD",
        repo_root / "docs" / "OPERATIONS.md",
        repo_root / "docs" / "PASS3_ARCHITECTURE_AUDIT.md",
        repo_root / "docs" / "PASS3_IMPLEMENTATION_PLAN.md",
        repo_root / "docs" / "FINAL_10_10_READINESS_REPORT.md",
    ]
    for src in doc_sources:
        if src.is_file():
            shutil.copy2(src, docs_out / src.name)
    design_doc = docs_out / "DESIGN_DOC.md"
    if not design_doc.exists():
        design_doc.write_text(
            "# Design Document\n\nSee `docs/DESIGN_DOC.md` and `docs/Technical_Design_Document.pdf` in the repository.\n",
            encoding="utf-8",
        )

    # Copy submission-level README from deliverables (used by readiness tests).
    readme_submission_src = repo_root / "deliverables" / "README_SUBMISSION.md"
    if readme_submission_src.is_file():
        shutil.copy2(readme_submission_src, out_dir / "README_SUBMISSION.md")

    return out_dir


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build submission/ directory.")
    parser.add_argument("--out", type=Path, default=Path("submission"))
    args = parser.parse_args(argv)
    out = build_submission(out_dir=args.out)
    print(f"Built {out}/")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
