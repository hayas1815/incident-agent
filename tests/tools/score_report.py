"""Full end-to-end scoring and confidence calibration report (test-only).

Runs every scenario in tests/expected through the full Level 1 pipeline
(intake -> graph/timeline -> triage -> investigate -> diagnose -> package),
scores each Package with ``tests.scoring.score``, and prints ``dev`` and
``held-out`` splits separately plus a CALIBRATION table.

Usage:
    python -m tests.tools.score_report [--config config/llm.yaml]
"""

from __future__ import annotations

import argparse
import tempfile
from pathlib import Path
from typing import Any

from agent.cli_triage import _build_client_from_config, _load_config
from agent.run import run_pipeline
from llm.client import GovernedClient
from llm.types import LLMError, ModelMessage, ModelRequest
from safety.masker import MaskSession
from tests.incident_factory.cli import generate_scenario
from tests.incident_factory.scenarios import SCENARIOS
from tests.scoring.expected_schema import ExpectedAnswer
from tests.scoring.score import score

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_EXPECTED_DIR = _REPO_ROOT / "tests" / "expected"


def _root_cause_ok(score_res: Any) -> bool:
    for check in score_res.checks:
        if check.name in ("root_cause_and_keywords", "root_cause_keywords", "root_cause_absent_when_false"):
            if not check.passed:
                return False
    return True


def _run_split(label: str, scenario_ids: list[str], cfg: dict[str, Any]) -> int:
    print(f"\n=== {label} ===")
    rows: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory() as tmp:
        tmp_root = Path(tmp)
        for sid in scenario_ids:
            exp = ExpectedAnswer.model_validate_json(
                (_EXPECTED_DIR / f"{sid}.json").read_text(encoding="utf-8")
            )
            bundle = generate_scenario(sid, output_dir=tmp_root / sid)
            try:
                pkg, inv_res, diag_bundle, stage_times = run_pipeline(
                    bundle,
                    cfg,
                    repo_root=_REPO_ROOT,
                )
            except Exception as exc:
                print(f"  {sid:<22} ERROR: {exc}")
                rows.append(
                    {
                        "scenario": sid,
                        "confidence": "low",
                        "score": 0.0,
                        "rc_ok": False,
                        "passed_checks": 0,
                        "total_checks": 0,
                        "wall_s": 0.0,
                    }
                )
                continue

            res = score(pkg, exp)
            passed = res.passed_count
            total = res.total_count
            verification_ok = (
                (pkg.diagnosis.root_cause is not None)
                == bool(diag_bundle.verification.root_cause_verified)
                and (pkg.recommendation is None or diag_bundle.verification.root_cause_verified)
            )
            rc_ok = _root_cause_ok(res) and verification_ok
            conf_lvl = pkg.diagnosis.confidence.level
            conf_score = pkg.diagnosis.confidence.score
            wall_s = stage_times.get("total", 0.0)
            rows.append(
                {
                    "scenario": sid,
                    "confidence": conf_lvl,
                    "score": conf_score,
                    "rc_ok": rc_ok,
                    "verification_ok": verification_ok,
                    "passed_checks": passed,
                    "total_checks": total,
                    "wall_s": wall_s,
                }
            )
            print(
                f"  {sid:<22} checks={passed}/{total} rc_ok={rc_ok!s:<5} "
                f"verification_ok={verification_ok!s:<5} "
                f"conf={conf_lvl:<6} ({conf_score:.2f}) wall={wall_s:.2f}s "
                f"inv={inv_res.status} claims={len(pkg.diagnosis.claims)}"
            )
            if not verification_ok:
                print("    FAIL verification_consistent: package/root-cause verifier mismatch")
            failed_checks = [c for c in res.checks if not c.passed]
            for fc in failed_checks:
                reason = fc.reason if len(fc.reason) <= 200 else fc.reason[:197] + "..."
                print(f"    FAIL {fc.name}: {reason}")

    print(f"\n  --- CALIBRATION ({label}) ---")
    print(f"  {'scenario':<22} {'confidence':<10} {'score':>6} {'root_cause_ok':<14}")
    wrong_high = 0
    for r in rows:
        print(
            f"  {r['scenario']:<22} {r['confidence']:<10} {r['score']:>6.2f} {str(r['rc_ok']):<14}"
        )
        if not r["rc_ok"] and r["confidence"] == "high":
            wrong_high += 1
    print(f"  wrong answers with high confidence: {wrong_high}")
    return wrong_high


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run full Level 1 score and calibration report.")
    parser.add_argument("--config", type=Path, default=Path("config/llm.yaml"))
    parser.add_argument("--dev-only", action="store_true", help="Run dev split only (skip held-out).")
    args = parser.parse_args(argv)

    cfg = _load_config(args.config)
    try:
        warmup_client, warmup_gov_cfg = _build_client_from_config(cfg)
        GovernedClient(warmup_client, MaskSession(), config=warmup_gov_cfg).complete(
            ModelRequest(
                system="Respond with JSON.",
                messages=[ModelMessage(role="user", content='{"ok": true}')],
                max_output_tokens=16,
                purpose="warmup",
            )
        )
        cold_load_s = float(getattr(warmup_client, "last_load_duration_s", 0.0))
        print(f"Warm-up cold-start load_duration_s: {cold_load_s:.3f}s")
    except LLMError as exc:
        print(f"ERROR: Model unreachable for warm-up: {exc}")
        return 1

    all_ids = sorted(p.stem for p in _EXPECTED_DIR.glob("*.json") if p.stem in SCENARIOS)
    dev_ids = [sid for sid in all_ids if SCENARIOS[sid].split == "dev"]
    held_ids = [sid for sid in all_ids if SCENARIOS[sid].split != "dev"]

    _run_split("dev", dev_ids, cfg)
    if not args.dev_only:
        _run_split("held-out", held_ids, cfg)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
