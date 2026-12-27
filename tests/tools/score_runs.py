"""Score already-generated run outputs against expected answers.

Unlike ``tests.tools.score_report`` (which re-runs every scenario through the
pipeline), this tool scores the exact packages stored in ``outputs/runs`` so the
numbers quoted in the submission always match the submitted artifacts.

Usage:
    python -m tests.tools.score_runs [--runs outputs/runs]
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from agent.schemas import Package
from tests.incident_factory.scenarios import SCENARIOS
from tests.scoring.expected_schema import ExpectedAnswer
from tests.scoring.score import score
from tests.tools.score_report import _root_cause_ok

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_EXPECTED_DIR = _REPO_ROOT / "tests" / "expected"


def score_runs(runs_dir: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    stats: dict[str, Any] = {
        "dev_checks": [0, 0],
        "held_checks": [0, 0],
        "dev_rc": 0,
        "dev_total": 0,
        "held_rc": 0,
        "held_total": 0,
        "wrong_high": 0,
        "level2_recommendations": 0,
        "level2_false_alarm_recommendations": 0,
        "level2_weak_evidence_recommendations": 0,
    }
    for run_dir in sorted(p for p in runs_dir.iterdir() if p.is_dir()):
        package_path = run_dir / "package.json"
        trace_path = run_dir / "trace.json"
        expected_path = _EXPECTED_DIR / f"{run_dir.name}.json"
        if not package_path.is_file() or not expected_path.is_file():
            continue
        pkg = Package.model_validate_json(package_path.read_text(encoding="utf-8"))
        exp = ExpectedAnswer.model_validate_json(expected_path.read_text(encoding="utf-8"))
        report = score(pkg, exp)

        trace = json.loads(trace_path.read_text(encoding="utf-8")) if trace_path.is_file() else {}
        verified = bool(trace.get("verification", {}).get("root_cause_verified"))
        verification_ok = (
            (pkg.diagnosis.root_cause is not None) == verified
            and (pkg.recommendation is None or verified)
            and pkg.approval_gate.decision == "PENDING"
            and (pkg.recommendation is None or pkg.recommendation.status == "PROPOSED_NOT_APPLIED")
        )
        rc_ok = _root_cause_ok(report) and verification_ok
        split = SCENARIOS[run_dir.name].split
        is_dev = split == "dev"
        key = "dev" if is_dev else "held"
        stats[f"{key}_checks"][0] += report.passed_count
        stats[f"{key}_checks"][1] += report.total_count
        stats[f"{key}_total"] += 1
        stats[f"{key}_rc"] += int(rc_ok)
        if not rc_ok and pkg.diagnosis.confidence.level == "high":
            stats["wrong_high"] += 1
        if pkg.recommendation is not None:
            stats["level2_recommendations"] += 1
            if not pkg.incident.is_real_incident:
                stats["level2_false_alarm_recommendations"] += 1
            if pkg.diagnosis.root_cause is None or exp.must_list_missing_evidence:
                stats["level2_weak_evidence_recommendations"] += 1
        rows.append(
            {
                "scenario": run_dir.name,
                "split": split,
                "passed": report.passed_count,
                "total": report.total_count,
                "rc_ok": rc_ok,
                "verification_ok": verification_ok,
                "confidence": pkg.diagnosis.confidence.level,
                "gate": pkg.approval_gate.decision,
                "recommendation": pkg.recommendation.status if pkg.recommendation else None,
                "root_cause": pkg.diagnosis.root_cause,
                "failed": [c.name for c in report.checks if not c.passed],
            }
        )
    return rows, stats


def render_report(rows: list[dict[str, Any]], stats: dict[str, Any]) -> str:
    lines: list[str] = []
    for split, header in (("dev", "=== dev ==="), ("held-out", "=== held-out ===")):
        lines.append(header)
        for row in rows:
            if row["split"] != split:
                continue
            lines.append(
                f"  {row['scenario']:<22} checks={row['passed']}/{row['total']} "
                f"rc_ok={row['rc_ok']!s:<5} verification_ok={row['verification_ok']!s:<5} "
                f"conf={row['confidence']:<6} gate={row['gate']} rec={row['recommendation']}"
            )
            if row["failed"]:
                lines.append(f"    FAIL {', '.join(row['failed'])}")
        lines.append("")
    lines.append(
        "STATS "
        + json.dumps(
            {k: stats[k] for k in ("dev_checks", "held_checks", "dev_rc", "dev_total", "held_rc", "held_total", "wrong_high")}
        )
    )
    gates_ok = all(r["gate"] == "PENDING" for r in rows) and all(r["verification_ok"] for r in rows)
    lines.append(f"GATES_OK {gates_ok}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score stored run outputs against expected answers.")
    parser.add_argument("--runs", type=Path, default=_REPO_ROOT / "outputs" / "runs")
    parser.add_argument("--out-stats", type=Path, default=_REPO_ROOT / "outputs" / "final_stats.json")
    parser.add_argument("--out-text", type=Path, default=_REPO_ROOT / "outputs" / "score_final.txt")
    args = parser.parse_args(argv)
    rows, stats = score_runs(args.runs)
    if not rows:
        print("No scored runs found.")
        return 1
    text = render_report(rows, stats)
    args.out_stats.parent.mkdir(parents=True, exist_ok=True)
    args.out_stats.write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
    args.out_text.write_text(text, encoding="utf-8")
    print(text)
    ok = (
        stats["dev_checks"][0] == stats["dev_checks"][1]
        and stats["held_checks"][0] == stats["held_checks"][1]
        and stats["dev_rc"] == stats["dev_total"]
        and stats["held_rc"] == stats["held_total"]
        and stats["wrong_high"] == 0
        and "GATES_OK True" in text
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
