"""CLI smoke check for the configured local/remote model server.

Usage:
    python -m llm.check_local
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel

from llm.client import GovernedClient
from llm.ollama_client import OllamaClient
from llm.openai_compatible_client import OpenAICompatibleClient
from llm.types import GovernedConfig, LLMError, ModelMessage, ModelRequest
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


def main() -> int:
    try:
        cfg = load_llm_config()
    except Exception as exc:
        print(f"ERROR: Could not read config/llm.yaml: {exc}")
        return 1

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
        print(f"ERROR: Unknown provider {provider!r} in config/llm.yaml")
        return 1

    gov_cfg = GovernedConfig(
        egress_enabled=bool(cfg.get("egress_enabled", False)),
        allowed_hosts=tuple(str(h) for h in cfg.get("allowed_hosts", [])),
        seed=seed,
    )
    gov = GovernedClient(inner, MaskSession(), config=gov_cfg)
    req = ModelRequest(
        system="Respond with JSON matching the schema.",
        messages=[ModelMessage(role="user", content='Return {"ok": true}')],
        max_output_tokens=64,
        response_schema=_PingOut,
        purpose="check_local",
    )

    try:
        resp = gov.complete(req)
    except LLMError as exc:
        print(f"MODEL CHECK FAILED: {exc}")
        return 1

    tps = (resp.output_tokens / resp.latency_seconds) if resp.latency_seconds > 0 else 0.0
    print(f"Provider:    {provider}")
    print(f"Model:       {inner.model_id}")
    print(f"Version:     {inner.model_version}")
    print(f"num_ctx:     {num_ctx}")
    print(f"think:       {getattr(inner, 'effective_think', 'n/a')}")
    print(f"Latency:     {resp.latency_seconds:.3f}s")
    print(f"Tokens/sec:  {tps:.1f}")
    if provider == "ollama":
        print(f"Memory:      {_read_ollama_ps_memory(inner)}")
    print(f"Manifest:    {json.dumps(gov.run_manifest())}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
