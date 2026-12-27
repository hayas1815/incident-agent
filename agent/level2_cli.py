"""Beginner-friendly CLI for observing Level 2 recommendation packages."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from agent.approval import apply_review

ROOT = Path(__file__).resolve().parent.parent


def _load_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"ERROR: cannot read {path}: {exc}")
        return None
    if not isinstance(data, dict):
        print(f"ERROR: {path} does not contain a JSON object")
        return None
    return data


def _review_record(package_path: Path) -> dict[str, Any] | None:
    approval_path = package_path.with_name("approval.json")
    if not approval_path.is_file():
        return None
    try:
        data = json.loads(approval_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"unreadable": True}
    return data if isinstance(data, dict) else {"unreadable": True}


def _run_incident(bundle: str, debug: bool = False) -> int:
    cmd = [sys.executable, "-m", "agent.run", bundle]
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
        data = _load_json(path)
        if data is None:
            continue
        inc = data.get("incident", {})
        rec = data.get("recommendation")
        state = "PROPOSED_NOT_APPLIED" if rec else "NONE"
        review = _review_record(path)
        review_state = (
            f" · review={review.get('decision')} by {review.get('reviewer')}"
            if review and not review.get("unreadable") and review.get("decision")
            else ""
        )
        print(
            f"- {inc.get('id', path.parent.name)}: "
            f"{inc.get('failure_domain', 'unknown')} · recommendation={state} · "
            f"gate=PENDING{review_state}"
        )
    return 0


def _explain(package_path: str) -> int:
    path = Path(package_path).resolve(strict=True)
    data = _load_json(path)
    if data is None:
        return 1
    inc = data.get("incident", {})
    diag = data.get("diagnosis", {})
    rec = data.get("recommendation")
    conf = diag.get("confidence") or {}
    print(f"Incident: {inc.get('title', 'unknown')}")
    print(f"Real incident: {inc.get('is_real_incident')}")
    print(f"Failure domain: {inc.get('failure_domain', 'unknown')}")
    print(f"Severity: {inc.get('severity', 'unknown')} — {inc.get('severity_justification', '')}")
    print(f"Component: {inc.get('first_affected_component') or 'unknown'}")
    print(f"Root cause: {diag.get('root_cause') or 'Not verified'}")
    print(f"Summary: {diag.get('summary') or 'not available'}")
    print(
        "Confidence: "
        f"{conf.get('level', 'unknown')} ({conf.get('score', '?')}) — "
        f"{conf.get('rationale', '')}"
    )
    if diag.get("missing_evidence"):
        print("Missing evidence:")
        for item in diag["missing_evidence"]:
            print(f"  - {item}")
    claims = diag.get("claims") or []
    if claims:
        print(f"\nVerified claims ({len(claims)}):")
        for claim in claims:
            ids = ", ".join(claim.get("evidence_ids") or [])
            print(f"  - {claim.get('id', '?')} [{ids}]: {claim.get('statement', '')}")
    if rec:
        print("\nRecommended action (PROPOSED_NOT_APPLIED — no change was made):")
        print(f"- Status: {rec.get('status', 'PROPOSED_NOT_APPLIED')}")
        print(f"- Action type: {rec.get('action_type', 'unknown')}")
        print(f"- Target: {rec.get('target', 'unknown')}")
        print(f"- Change: {rec.get('proposed_change', '')}")
        print(f"- Why: {rec.get('rationale', '')}")
        print("- Impacted components: " + ", ".join(rec.get("impacted_components") or []))
        print("- Risks:")
        for risk in rec.get("risks") or []:
            print(f"  • {risk}")
        print(f"- Validation: {rec.get('validation_plan', '')}")
        print(f"- Rollback: {rec.get('rollback', '')}")
        print("- Evidence: " + ", ".join(rec.get("evidence_ids") or []))
    else:
        print(
            "\nNo recommendation: the incident is a false alarm or the root cause "
            "remains unverified."
        )
    review = _review_record(path)
    if review:
        if review.get("unreadable"):
            print("\nReview record (separate approval.json): unreadable")
        else:
            print("\nReview record (separate approval.json; package unchanged):")
            print(f"- Decision: {review.get('decision')}")
            print(f"- Reviewer: {review.get('reviewer')}")
            print(f"- Notes: {review.get('notes') or '(none)'}")
            print(f"- Decided at: {review.get('decided_at', '')}")
            print(f"- Recorded status: {review.get('status', 'PROPOSED_NOT_APPLIED')}")
    else:
        print("\nNo human review record yet.")
    print("\nPackage approval gate: PENDING — no change was applied")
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
        try:
            return _explain(args.package)
        except FileNotFoundError:
            print(f"ERROR: package not found: {args.package}")
            return 1
    if args.command == "review":
        try:
            record = apply_review(
                args.package,
                decision=args.decision,
                reviewer=args.reviewer,
                notes=args.notes,
            )
        except (FileNotFoundError, ValueError) as exc:
            print(f"ERROR: {exc}")
            return 1
        out = str(Path(args.package).resolve().with_name("approval.json"))
        print(json.dumps(record.model_dump(mode="json"), indent=2))
        print(f"Review record written to {out}")
        print("No remediation was applied.")
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
