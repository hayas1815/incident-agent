"""End-to-end governed triage CLI (never reads expected answers).

Usage:
    python -m agent.cli_triage <bundle_dir> [--config config/llm.yaml]
        [--record outputs/replay.json | --replay outputs/replay.json]
"""

from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from agent.bundle_guard import BundleSafetyError, check_bundle_root
from agent.context import build_triage_context
from agent.intake import run_intake
from agent.playbooks import load_playbooks
from agent.triage import triage
from graph.dependency import build_graph
from graph.timeline import build_timeline
from llm.client import GovernedClient, ModelClient, ReplayModel
from llm.ollama_client import OllamaClient
from llm.openai_compatible_client import OpenAICompatibleClient
from llm.prompting import load_prompt_template
from llm.types import GovernedConfig, LLMBudget, LLMError, estimate_tokens
from safety.masker import MaskSession


def _section_tokens(prompt_body: str) -> dict[str, int]:
    markers = ("## SIGNALS", "## FACTS", "## EVIDENCE DIGEST", "## FULL EVIDENCE")
    positions: list[tuple[str, int]] = []
    for m in markers:
        idx = prompt_body.find(m)
        if idx != -1:
            positions.append((m, idx))
    positions.sort(key=lambda kv: kv[1])

    out: dict[str, int] = {}
    if positions:
        out["notice"] = estimate_tokens(prompt_body[: positions[0][1]])
    for i, (m, pos) in enumerate(positions):
        end = positions[i + 1][1] if i + 1 < len(positions) else len(prompt_body)
        key = m.replace("## ", "").lower().replace(" ", "_")
        out[key] = estimate_tokens(prompt_body[pos:end])
    return out


def _load_config(path: Path) -> dict[str, Any]:
    raw = path.read_text(encoding="utf-8")
    data = yaml.safe_load(raw)
    if not isinstance(data, dict):
        raise ValueError(f"{path} must be a YAML mapping")
    return data


def _build_client_from_config(
    cfg: dict[str, Any],
    *,
    record_path: Path | None = None,
    replay_path: Path | None = None,
    manifest: dict[str, Any] | None = None,
    expected_manifest: dict[str, Any] | None = None,
    allow_manifest_mismatch: bool = False,
) -> tuple[ModelClient, GovernedConfig]:
    provider = str(cfg.get("provider", "ollama"))
    model = str(cfg.get("model", "qwen3.5:4b"))
    base_url = str(cfg.get("base_url", "http://127.0.0.1:11434"))
    num_ctx = int(cfg.get("num_ctx", 8192))
    num_predict = int(cfg.get("num_predict", 1024))
    seed = int(cfg.get("seed", 0))
    timeout = float(cfg.get("timeout_seconds", 120))
    think = bool(cfg.get("think", False))
    api_key_env = cfg.get("api_key_env")

    if replay_path is not None:
        inner: ModelClient = ReplayModel(
            replay_path,
            mode="replay",
            expected_manifest=expected_manifest,
            allow_manifest_mismatch=allow_manifest_mismatch,
        )
    elif provider == "ollama":
        inner = OllamaClient(
            model,
            base_url=base_url,
            num_ctx=num_ctx,
            num_predict=num_predict,
            seed=seed,
            timeout_seconds=timeout,
            think=think,
        )
    elif provider == "openai_compatible":
        inner = OpenAICompatibleClient(
            model,
            base_url=base_url,
            api_key_env=str(api_key_env) if api_key_env else None,
            num_ctx=num_ctx,
            num_predict=num_predict,
            seed=seed,
            timeout_seconds=timeout,
        )
    else:
        raise ValueError(f"Unknown provider: {provider!r}")

    if record_path is not None and replay_path is None:
        inner = ReplayModel(record_path, mode="record", inner=inner, manifest=manifest)

    gov_cfg = GovernedConfig(
        egress_enabled=bool(cfg.get("egress_enabled", False)),
        allowed_hosts=tuple(str(h) for h in cfg.get("allowed_hosts", [])),
        seed=seed,
    )
    return inner, gov_cfg


def run_triage_pipeline(
    bundle_dir: Path,
    *,
    repo_root: Path,
    client: ModelClient,
    gov_cfg: GovernedConfig,
    token_budget: int = 5000,
    num_ctx: int = 8192,
    num_predict: int = 1024,
    out_dir: Path | None = None,
    playbooks_dir: Path | None = None,
    budget: LLMBudget | None = None,
    clock=None,
) -> dict[str, Any]:
    """Run check_bundle_root -> intake -> graph/timeline -> context -> triage."""
    resolved = check_bundle_root(bundle_dir, repo_root)
    session = MaskSession()
    ledger, report = run_intake(
        resolved,
        session,
        repo_root=repo_root,
        clock=clock,
    )
    graph = build_graph(ledger.all())
    timeline, _ = build_timeline(ledger.all())
    ctx = build_triage_context(
        report.signals,
        ledger,
        graph,
        timeline,
        report,
        token_budget=token_budget,
    )
    playbooks, _ = load_playbooks(playbooks_dir or (repo_root / "playbooks"))
    gov = GovernedClient(client, session, config=gov_cfg, budget=budget)

    t0 = time.monotonic()
    result = triage(
        report.signals,
        ctx,
        playbooks,
        gov,
        ledger=ledger,
        mask_session=session,
        graph=graph,
    )
    wall_s = time.monotonic() - t0

    usage = gov.usage
    manifest = gov.run_manifest()
    sec_tokens = _section_tokens(ctx.prompt_body)

    # Extract timing / calibration metrics from client (if HTTP client)
    inner = getattr(client, "_inner", None) or client
    load_s = float(getattr(inner, "last_load_duration_s", 0.0))
    prompt_eval_s = float(getattr(inner, "last_prompt_eval_duration_s", 0.0))
    eval_s = float(getattr(inner, "last_eval_duration_s", 0.0))
    est_prompt_tok = int(getattr(inner, "last_estimated_tokens", 0)) or ctx.estimated_tokens
    rep_prompt_tok = int(getattr(inner, "last_reported_tokens", 0)) or usage.input_tokens
    ratio = (rep_prompt_tok / est_prompt_tok) if est_prompt_tok > 0 else 0.0
    gen_tps = (usage.output_tokens / eval_s) if eval_s > 0 else 0.0

    sys_prompt, _ = load_prompt_template("triage.txt")
    projected_ctx = (token_budget + estimate_tokens(sys_prompt)) * max(ratio, 1.0) + num_predict
    ctx_fits = projected_ctx <= num_ctx
    safe_budget = max(
        1000, int((num_ctx - num_predict) / max(ratio, 1.0)) - estimate_tokens(sys_prompt) - 256
    )

    payload: dict[str, Any] = {
        "scenario": bundle_dir.name,
        "manifest": manifest,
        "usage": usage.model_dump(mode="json"),
        "context_tokens": sec_tokens,
        "context_total_estimated": ctx.estimated_tokens,
        "timing": {
            "load_duration_s": round(load_s, 4),
            "prompt_eval_duration_s": round(prompt_eval_s, 4),
            "eval_duration_s": round(eval_s, 4),
            "generation_tokens_per_s": round(gen_tps, 2),
            "wall_time_s": round(wall_s, 4),
        },
        "token_calibration": {
            "estimated_prompt_tokens": est_prompt_tok,
            "reported_prompt_tokens": rep_prompt_tok,
            "ratio_rep_over_est": round(ratio, 4),
            "num_ctx": num_ctx,
            "num_predict": num_predict,
            "projected_tokens": int(projected_ctx),
            "fits_num_ctx": ctx_fits,
            "suggested_safe_budget": None if ctx_fits else safe_budget,
        },
        "retry_fired": usage.calls > 1,
        "triage_result": result.model_dump(mode="json"),
    }

    if out_dir is not None:
        dest = out_dir / bundle_dir.name / "triage.json"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(
            json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        payload["output_path"] = str(dest)

    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run end-to-end governed triage on a bundle.")
    parser.add_argument("bundle_dir", type=Path)
    parser.add_argument("--config", type=Path, default=Path("config/llm.yaml"))
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--record", type=Path, default=None)
    group.add_argument("--replay", type=Path, default=None)
    parser.add_argument("--out-dir", type=Path, default=Path("outputs/runs"))
    args = parser.parse_args(argv)

    repo_root = Path.cwd()
    try:
        cfg = _load_config(args.config)
        client, gov_cfg = _build_client_from_config(
            cfg,
            record_path=args.record,
            replay_path=args.replay,
        )
        payload = run_triage_pipeline(
            args.bundle_dir,
            repo_root=repo_root,
            client=client,
            gov_cfg=gov_cfg,
            token_budget=int(cfg.get("triage_context_token_budget", 5000)),
            num_ctx=int(cfg.get("num_ctx", 8192)),
            num_predict=int(cfg.get("num_predict", 1024)),
            out_dir=args.out_dir,
        )
    except (BundleSafetyError, LLMError, FileNotFoundError, ValueError) as exc:
        print(f"ERROR: {exc}")
        return 1

    print(json.dumps(payload, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
