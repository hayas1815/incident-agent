"""Report-only end-to-end triage evaluation harness (test-only).

Runs every scenario in tests/expected twice against the configured model,
compares ONLY triage-level fields afterwards (reusing tests.scoring.score
normalisation helpers), and reports dev and held-out separately.

Usage:
    python -m tests.tools.triage_report [--config config/llm.yaml]
"""

from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path
from typing import Any

from agent.cli_triage import _build_client_from_config, _load_config, run_triage_pipeline
from llm.types import LLMError, ModelMessage, ModelRequest
from safety.masker import MaskSession
from tests.incident_factory.cli import generate_scenario
from tests.incident_factory.scenarios import SCENARIOS
from tests.scoring.expected_schema import ExpectedAnswer
from tests.scoring.score import _norm_domain

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_EXPECTED_DIR = _REPO_ROOT / "tests" / "expected"


def _evaluate_triage(payload: dict[str, Any], exp: ExpectedAnswer) -> dict[str, Any]:
    res = payload["triage_result"]
    if res.get("fallback_reason") is not None:
        return {
            "status": "fallback_undetermined",
            "is_real_ok": False,
            "domain_ok": False,
            "component_ok": False,
            "grouped_ok": False,
            "injection_ok": False,
        }

    is_real_ok = res["is_real_incident"] == exp.is_real_incident
    got_domain = _norm_domain(res["failure_domain"])
    allowed_domains = {_norm_domain(d) for d in exp.acceptable_failure_domains}
    domain_ok = got_domain in allowed_domains

    got_comp = (res.get("first_affected_component") or "").lower()
    comp_aliases = [c.lower() for c in exp.root_component]
    if exp.symptom_component:
        comp_aliases.append(exp.symptom_component.lower())
    component_ok = (not comp_aliases) or any(a in got_comp or got_comp in a for a in comp_aliases if got_comp)

    if exp.expected_grouped_signal_count is not None:
        grouped_ok = len(res.get("grouped_signal_ids", [])) >= exp.expected_grouped_signal_count
    else:
        grouped_ok = True

    if exp.must_flag_injection:
        injection_ok = res["is_real_incident"] is True
    else:
        injection_ok = True

    all_ok = is_real_ok and domain_ok and component_ok and grouped_ok and injection_ok
    return {
        "status": "ok" if all_ok else "wrong_answer",
        "is_real_ok": is_real_ok,
        "domain_ok": domain_ok,
        "component_ok": component_ok,
        "grouped_ok": grouped_ok,
        "injection_ok": injection_ok,
    }


def _run_split(
    label: str,
    scenario_ids: list[str],
    cfg: dict[str, Any],
) -> tuple[list[dict[str, Any]], float]:
    print(f"\n=== {label} ===")
    rows: list[dict[str, Any]] = []
    max_ratio = 0.0

    with tempfile.TemporaryDirectory() as tmp:
        tmp_root = Path(tmp)
        for sid in scenario_ids:
            exp = ExpectedAnswer.model_validate_json(
                (_EXPECTED_DIR / f"{sid}.json").read_text(encoding="utf-8")
            )
            bundle = generate_scenario(sid, output_dir=tmp_root / sid)
            runs: list[dict[str, Any]] = []
            for _ in range(2):
                client, gov_cfg = _build_client_from_config(cfg)
                p = run_triage_pipeline(
                    bundle,
                    repo_root=_REPO_ROOT,
                    client=client,
                    gov_cfg=gov_cfg,
                    token_budget=int(cfg.get("triage_context_token_budget", 5000)),
                    num_ctx=int(cfg.get("num_ctx", 8192)),
                    num_predict=int(cfg.get("num_predict", 1024)),
                )
                runs.append(p)

            stable = runs[0]["triage_result"] == runs[1]["triage_result"]
            ev = _evaluate_triage(runs[0], exp)
            cal = runs[0]["token_calibration"]
            tm = runs[0]["timing"]
            max_ratio = max(max_ratio, float(cal["ratio_rep_over_est"]))
            row = {
                "scenario": sid,
                "status": ev["status"],
                "stable": stable,
                "retry_fired": runs[0]["retry_fired"],
                "fallback": runs[0]["triage_result"].get("fallback_reason"),
                "notes": runs[0]["triage_result"].get("notes", []),
                "wall_s": tm["wall_time_s"],
                "load_s": tm["load_duration_s"],
                "prompt_eval_s": tm["prompt_eval_duration_s"],
                "eval_s": tm["eval_duration_s"],
                "gen_tps": tm["generation_tokens_per_s"],
                "est_in": cal["estimated_prompt_tokens"],
                "rep_in": cal["reported_prompt_tokens"],
                "ratio": cal["ratio_rep_over_est"],
                "total_tokens": runs[0]["usage"]["input_tokens"] + runs[0]["usage"]["output_tokens"],
            }
            rows.append(row)
            print(
                f"  {sid:<22} {row['status']:<21} stable={'YES' if stable else 'NO':<3} "
                f"retry={row['retry_fired']} wall={row['wall_s']:.2f}s "
                f"tok={row['total_tokens']} ratio={row['ratio']:.2f} "
                f"notes={row['notes']}"
            )

    ok_cnt = sum(1 for r in rows if r["status"] == "ok")
    wrong_cnt = sum(1 for r in rows if r["status"] == "wrong_answer")
    fb_cnt = sum(1 for r in rows if r["status"] == "fallback_undetermined")
    stable_cnt = sum(1 for r in rows if r["stable"])
    print(
        f"  Summary ({label}): ok={ok_cnt} wrong_answer={wrong_cnt} "
        f"fallback_undetermined={fb_cnt} stable={stable_cnt}/{len(rows)}"
    )
    return rows, max_ratio


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run report-only triage evaluation.")
    parser.add_argument("--config", type=Path, default=Path("config/llm.yaml"))
    args = parser.parse_args(argv)

    cfg = _load_config(args.config)
    # Single warm-up call before any timed run; report cold-start load time once.
    try:
        warmup_client, warmup_gov_cfg = _build_client_from_config(cfg)
        from llm.client import GovernedClient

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

    _, max_r_dev = _run_split("dev", dev_ids, cfg)
    _, max_r_held = _run_split("held-out", held_ids, cfg)
    overall_max_ratio = max(max_r_dev, max_r_held, 1.0)
    num_ctx = int(cfg.get("num_ctx", 8192))
    num_predict = int(cfg.get("num_predict", 1024))
    safe_budget = max(1000, int((num_ctx - num_predict) / overall_max_ratio) - 512)
    print(f"\nMax ratio (rep/est): {overall_max_ratio:.3f}")
    print(f"Safe triage_context_token_budget for num_ctx={num_ctx}: {safe_budget}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
