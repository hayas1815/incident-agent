#!/usr/bin/env python3
"""Assemble the clean final submission archive from verified artifacts.

The archive is written to ``deliverables/Team_EiGen_Final_Submission.zip`` with
the same top-level layout documented in ``deliverables/README_SUBMISSION.md``.
It deliberately excludes internal audits, expected answers, environment files,
and source-archive snapshots of the submission itself.
"""

from __future__ import annotations

import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DELIVERABLES = ROOT / "deliverables"
SUBMISSION = ROOT / "submission"
OUT = DELIVERABLES / "Team_EiGen_Final_Submission.zip"
PREFIX = "Team_EiGen_Final_Submission"

OUTPUT_FILES = (
    "package.json",
    "package.html",
    "trace.json",
    "usage.json",
    "reasoning.md",
    "run_manifest.json",
    "integrity.json",
)


def add(zf: zipfile.ZipFile, src: Path, arcname: str) -> None:
    if not src.is_file():
        raise FileNotFoundError(f"missing required artifact: {src}")
    zf.write(src, arcname=f"{PREFIX}/{arcname}")


def main() -> int:
    runs = sorted(
        p
        for p in (SUBMISSION / "generated_outputs").iterdir()
        if p.is_dir() and (p / "package.json").is_file()
    )
    if len(runs) != 13:
        raise SystemExit(f"expected 13 generated output folders, found {len(runs)}")

    with zipfile.ZipFile(OUT, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        add(zf, DELIVERABLES / "README.md", "README.md")
        add(zf, DELIVERABLES / "Team_EiGen_Presentation.pdf", "Presentation/Team_EiGen_Presentation.pdf")
        add(zf, DELIVERABLES / "Team_EiGen_Presentation.pptx", "Presentation/Team_EiGen_Presentation.pptx")
        add(zf, DELIVERABLES / "SOURCE_CODE.md", "Source_Code_Reference/SOURCE_CODE.md")
        add(zf, SUBMISSION / "incident-agent-source.zip", "Source_Code_Reference/incident-agent-source.zip")
        add(zf, DELIVERABLES / "Team_EiGen_Final_Demo.mp4", "Demo/Team_EiGen_Final_Demo.mp4")
        add(zf, SUBMISSION / "sample_incidents.zip", "Sample_Incidents.zip")
        add(zf, ROOT / "docs" / "USAGE_DECLARATION.md", "Usage_Declaration/USAGE_DECLARATION.md")

        documentation = {
            "README_SUBMISSION.md": DELIVERABLES / "README_SUBMISSION.md",
            "SUBMISSION_CHECKLIST.md": DELIVERABLES / "SUBMISSION_CHECKLIST.md",
            "SUBMISSION_FORM_ANSWERS.md": DELIVERABLES / "SUBMISSION_FORM_ANSWERS.md",
            "FINAL_DELIVERABLE_COMPLIANCE_MATRIX.md": DELIVERABLES / "FINAL_DELIVERABLE_COMPLIANCE_MATRIX.md",
            "FINAL_VIDEO_REVIEW.md": DELIVERABLES / "FINAL_VIDEO_REVIEW.md",
            "SOURCE_CODE.md": DELIVERABLES / "SOURCE_CODE.md",
            "DESIGN_DOC.md": ROOT / "docs" / "DESIGN_DOC.md",
            "Technical_Design_Document.pdf": ROOT / "docs" / "Technical_Design_Document.pdf",
            "LEVEL2_DESIGN.md": ROOT / "docs" / "LEVEL2_DESIGN.md",
            "SUBMISSION_READINESS.md": ROOT / "docs" / "SUBMISSION_READINESS.md",
            "TEAMMATE_GUIDE.md": ROOT / "docs" / "TEAMMATE_GUIDE.md",
            "OUTPUT_SCHEMA.md": ROOT / "docs" / "OUTPUT_SCHEMA.md",
            "package.schema.json": ROOT / "docs" / "package.schema.json",
            "OPERATIONS.md": ROOT / "docs" / "OPERATIONS.md",
            "BUNDLE_FORMAT.md": ROOT / "docs" / "BUNDLE_FORMAT.md",
            "ADD_A_FAILURE_CLASS.md": ROOT / "docs" / "ADD_A_FAILURE_CLASS.md",
            "RULES.MD": ROOT / "docs" / "RULES.MD",
            "USAGE_DECLARATION.md": ROOT / "docs" / "USAGE_DECLARATION.md",
            "THIRD_PARTY.md": ROOT / "THIRD_PARTY.md",
        }
        for name, src in documentation.items():
            add(zf, src, f"Documentation/{name}")

        for run_dir in runs:
            scenario = run_dir.name
            for fname in OUTPUT_FILES:
                add(
                    zf,
                    run_dir / fname,
                    f"Generated_Outputs/{scenario}/{fname}",
                )
            add(
                zf,
                run_dir / "package.json",
                f"Approval_Packages/{scenario}.package.json",
            )
            add(
                zf,
                run_dir / "reasoning.md",
                f"Reasoning_Traces/{scenario}.reasoning.md",
            )
            add(
                zf,
                run_dir / "trace.json",
                f"Reasoning_Traces/{scenario}.trace.json",
            )

    print(f"Wrote {OUT} ({OUT.stat().st_size / 1e6:.2f} MB, {len(runs)} scenarios)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
