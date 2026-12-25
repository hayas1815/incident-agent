"""Beginner-friendly CLI for observing Level 2 recommendation packages."""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

from agent.approval import apply_review

ROOT = Path(__file__).resolve().parent.parent


def _run_incident(bundle: str, debug: bool = False) -> int:
    cmd = [str(ROOT / ".venv/bin/python"), "-m", "agent.run", bundle]
    if debug:
        cmd.append("--debug")
    return subprocess.run(cmd, cwd=ROOT, check=False).returncode


def _list_packages() -> int:
    roots = sorted((ROOT / "outputs/runs").glob("*/package.json"))
    if not roots:
        print("No packages found. Run an incident first.")
        return 1
    print("Available incident packages:")
    for path in roots:
        data = json.loads(path.read_text(encoding="utf-8"))
        inc = data["incident"]
        rec = data.get("recommendation")
        state = "PROPOSED_NOT_APPLIED" if rec else "NONE"
        print(f"- {inc['id']}: {inc['failure_domain']} · recommendation={state} · gate=PENDING")
    return 0


def _explain(package_path: str) -> int:
    path = Path(package_path).resolve(strict=True)
    data = json.loads(path.read_text(encoding="utf-8"))
    inc = data["incident"]
    diag = data["diagnosis"]
    rec = data.get("recommendation")
    print(f"Incident: {inc['title']}")
    print(f"Real incident: {inc['is_real_incident']}")
    print(f"Failure domain: {inc['failure_domain']}")
    print(f"Component: {inc.get('first_affected_component') or 'unknown'}")
    print(f"Root cause: {diag.get('root_cause') or 'Not verified'}")
    if rec:
        print("\nRecommended action (NOT APPLIED):")
        print(f"- Target: {rec['target']}")
        print(f"- Change: {rec['proposed_change']}")
        print(f"- Why: {rec['rationale']}")
        print("- Risks:")
        for risk in rec["risks"]:
            print(f"  • {risk}")
        print(f"- Validation: {rec['validation_plan']}")
        print(f"- Rollback: {rec['rollback']}")
        print("- Evidence: " + ", ".join(rec["evidence_ids"]))
    else:
        print("\nNo recommendation: the incident is false alarm or root cause remains unverified.")
    print("\nApproval gate: PENDING — no change was applied")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Incident Agent Level 2 — proposal and human-review CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="Run one incident bundle")
    run.add_argument("bundle", help="Incident bundle directory")
    run.add_argument("--debug", action="store_true")

    sub.add_parser("list", help="List available package outputs")

    explain = sub.add_parser("explain", help="Explain one package.json in plain language")
    explain.add_argument("package", help="Path to package.json")

    review = sub.add_parser("review", help="Record a human review decision (never applies a change)")
    review.add_argument("package", help="Path to package.json")
    review.add_argument("decision", choices=["approve", "reject", "request_more_investigation"])
    review.add_argument("--reviewer", required=True)
    review.add_argument("--notes", default="")

    args = parser.parse_args(argv)
    if args.command == "run":
        return _run_incident(args.bundle, args.debug)
    if args.command == "list":
        return _list_packages()
    if args.command == "explain":
        return _explain(args.package)
    if args.command == "review":
        record = apply_review(args.package, decision=args.decision, reviewer=args.reviewer, notes=args.notes)
        out = str(Path(args.package).resolve().with_name("approval.json"))
        print(json.dumps(record.model_dump(mode="json"), indent=2))
        print(f"Review record written to {out}")
        print("No remediation was applied.")
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
