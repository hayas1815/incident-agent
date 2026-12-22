"""CLI smoke check for the configured local/remote model server.

Usage:
    python -m llm.check_local [--long]
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel

from llm.client import GovernedClient
from llm.ollama_client import OllamaClient
from llm.openai_compatible_client import OpenAICompatibleClient
from llm.prompting import load_prompt_template
from llm.types import (
    GovernedConfig,
    LLMError,
    ModelMessage,
    ModelRequest,
    estimate_tokens,
)
from safety.masker import MaskSession


class _PingOut(BaseModel):
    ok: bool


def load_llm_config(path: str | Path = "config/llm.yaml") -> dict[str, Any]:
    raw = Path(path).read_text(encoding="utf-8")
    data = yaml.safe_load(raw)
    if not isinstance(data, dict):
        raise ValueError("config/llm.yaml must be a YAML mapping")
    return data


def _read_ollama_ps_memory(client: OllamaClient) -> str:
    try:
        status, data = client._http_json("GET", "/api/ps")
    except LLMError:
        return "unavailable"
    if status != 200:
        return "unavailable"
    models = data.get("models")
    if isinstance(models, list):
        for entry in models:
            if isinstance(entry, dict) and entry.get("name") == client.model_id:
                size = entry.get("size")
                if isinstance(size, int) and size > 0:
                    return f"{size / (1024 ** 3):.2f} GiB"
    return "not loaded / unavailable"


def _build_client(cfg: dict[str, Any]) -> tuple[str, Any, GovernedConfig]:
    provider = str(cfg.get("provider", "ollama"))
    model = str(cfg.get("model", "qwen3.5:4b"))
    base_url = str(cfg.get("base_url", "http://127.0.0.1:11434"))
    num_ctx = int(cfg.get("num_ctx", 8192))
    num_predict = int(cfg.get("num_predict", 1024))
    seed = int(cfg.get("seed", 0))
    timeout = float(cfg.get("timeout_seconds", 120))
    think = bool(cfg.get("think", False))
    api_key_env = cfg.get("api_key_env")

    if provider == "ollama":
        inner: Any = OllamaClient(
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
        raise ValueError(f"Unknown provider {provider!r} in config/llm.yaml")

    gov_cfg = GovernedConfig(
        egress_enabled=bool(cfg.get("egress_enabled", False)),
        allowed_hosts=tuple(str(h) for h in cfg.get("allowed_hosts", [])),
        seed=seed,
    )
    return provider, inner, gov_cfg


def _long_filler_prompt(target_tokens: int = 4000) -> str:
    unit = "Generic synthetic benchmark line for prompt processing measurement.\n"
    unit_tok = max(1, estimate_tokens(unit))
    repeats = max(1, target_tokens // unit_tok)
    return (unit * repeats) + '\nRespond only with {"ok": true}.'


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check configured local/remote model.")
    parser.add_argument("--config", type=Path, default=Path("config/llm.yaml"))
    parser.add_argument(
        "--long",
        action="store_true",
        help="Run a warm-up call plus a synthetic ~4000-token benchmark prompt.",
    )
    args = parser.parse_args(argv)

    try:
        cfg = load_llm_config(args.config)
        provider, inner, gov_cfg = _build_client(cfg)
    except Exception as exc:
        print(f"ERROR: {exc}")
        return 1

    num_ctx = int(cfg.get("num_ctx", 8192))
    num_predict = int(cfg.get("num_predict", 1024))
    triage_budget = int(cfg.get("triage_context_token_budget", 5000))
    gov = GovernedClient(inner, MaskSession(), config=gov_cfg)

    warmup_req = ModelRequest(
        system="Respond with JSON matching the schema.",
        messages=[ModelMessage(role="user", content='Return {"ok": true}')],
        max_output_tokens=64,
        response_schema=_PingOut,
        purpose="warmup",
    )

    try:
        warmup_resp = gov.complete(warmup_req)
    except LLMError as exc:
        print(f"MODEL CHECK FAILED: {exc}")
        return 1

    cold_load_s = getattr(inner, "last_load_duration_s", 0.0)
    print(f"Provider:          {provider}")
    print(f"Model:             {inner.model_id}")
    print(f"Version:           {inner.model_version}")
    print(f"num_ctx:           {num_ctx}")
    print(f"think:             {getattr(inner, 'effective_think', 'n/a')}")
    print(f"Warmup load_s:     {cold_load_s:.3f}s")
    if provider == "ollama":
        print(f"Memory:            {_read_ollama_ps_memory(inner)}")

    if args.long:
        long_text = _long_filler_prompt(4000)
        long_req = ModelRequest(
            system="Respond with JSON matching the schema.",
            messages=[ModelMessage(role="user", content=long_text)],
            max_output_tokens=64,
            response_schema=_PingOut,
            purpose="benchmark_long",
        )
        t0 = time.monotonic()
        try:
            resp = gov.complete(long_req)
        except LLMError as exc:
            print(f"LONG BENCHMARK FAILED: {exc}")
            return 1
        wall_s = time.monotonic() - t0
        p_dur = getattr(inner, "last_prompt_eval_duration_s", 0.0)
        e_dur = getattr(inner, "last_eval_duration_s", 0.0)
        est_in = getattr(inner, "last_estimated_tokens", 0)
        rep_in = getattr(inner, "last_reported_tokens", resp.input_tokens)
        ratio = (rep_in / est_in) if est_in > 0 else 0.0
        p_tps = (rep_in / p_dur) if p_dur > 0 else 0.0
        e_tps = (resp.output_tokens / e_dur) if e_dur > 0 else 0.0

        sys_prompt, _ = load_prompt_template("triage.txt")
        sys_est = estimate_tokens(sys_prompt)
        projected = (triage_budget + sys_est) * max(ratio, 1.0) + num_predict
        fits = projected <= num_ctx
        print(f"Long est tokens:   {est_in}")
        print(f"Long rep tokens:   {rep_in}")
        print(f"Ratio (rep/est):   {ratio:.3f}")
        print(f"prompt_eval_s:     {p_dur:.3f}s ({p_tps:.1f} tok/s)")
        print(f"eval_s:            {e_dur:.3f}s ({e_tps:.1f} tok/s)")
        print(f"Wall time:         {wall_s:.3f}s")
        print(f"Context fit check: projected={int(projected)} vs num_ctx={num_ctx} -> {'FITS' if fits else 'EXCEEDS'}")
        if not fits:
            safe = max(1000, int((num_ctx - num_predict) / max(ratio, 1.0)) - sys_est - 256)
            print(f"Suggested safe triage_context_token_budget: {safe}")
    else:
        tps = (warmup_resp.output_tokens / warmup_resp.latency_seconds) if warmup_resp.latency_seconds > 0 else 0.0
        print(f"Latency:           {warmup_resp.latency_seconds:.3f}s")
        print(f"Tokens/sec:        {tps:.1f}")
        print("Note: the ratio from this tiny check prompt is NOT representative; run with --long.")

    print(f"Manifest:          {json.dumps(gov.run_manifest())}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
