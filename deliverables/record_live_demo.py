#!/usr/bin/env python3
"""Record genuine live demo artifacts for the final video.

Runs the real local-model pipeline, verifies a recorded replay, and records a
separate human-approval decision on a copy of the package. Nothing in the
packaged outputs is modified. All outputs go to ``outputs/demo_live/``.

Usage:
    .venv\\Scripts\\python.exe deliverables\\record_live_demo.py [scenario]
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIVE_DIR = ROOT / "outputs" / "demo_live"
PYTHON = ROOT / ".venv" / "Scripts" / "python.exe"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _run_capture(cmd: list[str], cwd: Path = ROOT) -> dict:
    started = time.monotonic()
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )
    lines: list[dict] = []
    assert proc.stdout is not None
    for raw in proc.stdout:
        lines.append(
            {
                "t": round(time.monotonic() - started, 3),
                "text": raw.rstrip("\r\n"),
            }
        )
    rc = proc.wait()
    elapsed = round(time.monotonic() - started, 3)
    return {
        "cmd": cmd,
        "cwd": str(cwd),
        "returncode": rc,
        "elapsed_s": elapsed,
        "lines": lines,
    }


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    scenario = args[0] if args else "sql_error_dev"
    bundle = ROOT / "outputs" / "incidents" / scenario
    if not bundle.is_dir():
        print(f"ERROR: missing bundle {bundle}")
        return 1
    if LIVE_DIR.exists():
        shutil.rmtree(LIVE_DIR)
    LIVE_DIR.mkdir(parents=True)

    out_dir = LIVE_DIR / scenario
    replay_path = LIVE_DIR / "replay.json"

    print(f"[1/3] Live pipeline run: {scenario}", flush=True)
    run = _run_capture(
        [
            str(PYTHON),
            "-m",
            "agent.run",
            str(bundle),
            "--record",
            str(replay_path),
            "--out-dir",
            str(out_dir),
        ]
    )
    run["scenario"] = scenario
    (LIVE_DIR / "live_run.json").write_text(
        json.dumps(run, indent=2), encoding="utf-8"
    )
    print(
        f"      rc={run['returncode']} elapsed={run['elapsed_s']}s",
        flush=True,
    )
    if run["returncode"] != 0 or not (out_dir / "package.json").is_file():
        print("ERROR: live pipeline run failed")
        for line in run["lines"][-20:]:
            print("   ", line["text"])
        return 1

    print("[2/3] Replay verification", flush=True)
    replay_script = r"""
import json, sys, time
from pathlib import Path
from agent.cli_triage import _load_config
from agent.run import deterministic_package_payload, verify_replay
from agent.schemas import Package
root = Path(sys.argv[1]).resolve()
scenario = sys.argv[2]
out_dir = root / "outputs" / "demo_live" / scenario
replay_path = root / "outputs" / "demo_live" / "replay.json"
bundle = root / "outputs" / "incidents" / scenario
cfg = _load_config(root / "config" / "llm.yaml")
expected = deterministic_package_payload(
    Package.model_validate_json((out_dir / "package.json").read_text(encoding="utf-8"))
)
t0 = time.monotonic()
result = verify_replay(
    bundle,
    cfg,
    replay_path,
    expected_payload=expected,
    repo_root=root,
)
result["wall_clock_seconds"] = round(time.monotonic() - t0, 3)
print(json.dumps(result, indent=2))
"""
    replay = _run_capture(
        [str(PYTHON), "-c", replay_script, str(ROOT), scenario]
    )
    replay_text = "\n".join(line["text"] for line in replay["lines"])
    (LIVE_DIR / "replay_stdout.txt").write_text(replay_text + "\n", encoding="utf-8")
    (LIVE_DIR / "replay_cmd.json").write_text(
        json.dumps(
            {
                "returncode": replay["returncode"],
                "elapsed_s": replay["elapsed_s"],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(
        f"      rc={replay['returncode']} elapsed={replay['elapsed_s']}s",
        flush=True,
    )

    print("[3/3] Human approval CLI on a separate copy", flush=True)
    review_dir = LIVE_DIR / "review"
    review_dir.mkdir(parents=True)
    review_pkg = review_dir / "package.json"
    shutil.copy2(out_dir / "package.json", review_pkg)
    before_sha = _sha256(review_pkg)
    review = _run_capture(
        [
            str(PYTHON),
            "-m",
            "agent.level2_cli",
            "review",
            str(review_pkg),
            "approve",
            "--reviewer",
            "Team EiGen Live Demo",
            "--notes",
            "Sandbox review only; no remediation applied",
        ]
    )
    explain = _run_capture(
        [
            str(PYTHON),
            "-m",
            "agent.level2_cli",
            "explain",
            str(review_pkg),
        ]
    )
    after_sha = _sha256(review_pkg)
    approval = {
        "review": review,
        "explain": explain,
        "package_sha256_before": before_sha,
        "package_sha256_after": after_sha,
        "package_unchanged": before_sha == after_sha,
        "approval_record": (
            json.loads((review_dir / "approval.json").read_text(encoding="utf-8"))
            if (review_dir / "approval.json").is_file()
            else None
        ),
    }
    (LIVE_DIR / "approval_check.json").write_text(
        json.dumps(approval, indent=2), encoding="utf-8"
    )
    print(
        f"      rc={review['returncode']} package_unchanged={approval['package_unchanged']}",
        flush=True,
    )
    print(f"Recorded live demo artifacts in {LIVE_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
