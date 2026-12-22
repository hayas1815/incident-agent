"""Local Ollama HTTP client implementing ModelClient (stdlib HTTP only)."""

from __future__ import annotations

import http.client
import json
import re
import socket
import time
from urllib.parse import urlsplit

from llm.client import compute_prompt_hash, validate_endpoint_host
from llm.types import (
    ContextTooLarge,
    ModelRequest,
    ModelResponse,
    ProviderError,
    estimate_tokens,
)

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_THINK_TAG_RE = re.compile(r"<think>", re.IGNORECASE)


def parse_and_validate_base_url(base_url: str) -> tuple[str, str, int, str]:
    """Validate ``base_url`` and return ``(scheme, host, port, base_path)``."""
    if not base_url or any(ch.isspace() for ch in base_url):
        raise ValueError(f"Invalid base_url (empty or contains whitespace): {base_url!r}")
    if "@" in base_url:
        raise ValueError(f"Invalid base_url (must not contain '@'): {base_url!r}")
    parsed = urlsplit(base_url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"Unsupported base_url scheme: {parsed.scheme!r}")
    if not parsed.hostname:
        raise ValueError(f"Missing hostname in base_url: {base_url!r}")
    clean_host = validate_endpoint_host(parsed.hostname)
    if clean_host is None:
        raise ValueError(f"Invalid host in base_url: {parsed.hostname!r}")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    base_path = parsed.path.rstrip("/")
    return parsed.scheme, clean_host, port, base_path


class OllamaClient:
    """Client for Ollama's ``/api/chat`` endpoint with overflow and digest checks."""

    def __init__(
        self,
        model: str = "qwen3.5:4b",
        *,
        base_url: str = "http://127.0.0.1:11434",
        num_ctx: int = 8192,
        num_predict: int = 1024,
        seed: int = 0,
        timeout_seconds: float = 120.0,
        think: bool = False,
    ) -> None:
        scheme, host, port, base_path = parse_and_validate_base_url(base_url)
        self._scheme = scheme
        self._host = host
        self._port = port
        self._base_path = base_path
        self._num_ctx = num_ctx
        self._num_predict = num_predict
        self._seed = seed
        self._timeout_seconds = timeout_seconds
        self._requested_think = think
        self.effective_think: bool = think
        self.model_id = model
        self.model_version = model
        self.endpoint_host = host
        self.is_offline = host in _LOOPBACK_HOSTS
        self.last_token_ratio: float | None = None
        self.last_estimated_tokens: int = 0
        self.last_reported_tokens: int = 0
        self.last_load_duration_s: float = 0.0
        self.last_prompt_eval_duration_s: float = 0.0
        self.last_eval_duration_s: float = 0.0
        self.digest_note: str | None = None
        self._digest_fetched = False

    def _http_json(
        self,
        method: str,
        path: str,
        payload: dict[str, object] | None = None,
    ) -> tuple[int, dict[str, object]]:
        conn_cls = (
            http.client.HTTPSConnection
            if self._scheme == "https"
            else http.client.HTTPConnection
        )
        conn = conn_cls(self._host, self._port, timeout=self._timeout_seconds)
        try:
            headers = {"Content-Type": "application/json"}
            body = json.dumps(payload).encode("utf-8") if payload is not None else None
            conn.request(method, f"{self._base_path}{path}", body=body, headers=headers)
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                data = json.loads(raw) if raw.strip() else {}
            except ValueError:
                data = {"error": raw.strip()[:200]}
            return resp.status, data if isinstance(data, dict) else {}
        except ConnectionRefusedError as exc:
            raise ProviderError(
                f"Cannot connect to Ollama at {self._host}:{self._port}. "
                "Start it with: ollama serve"
            ) from exc
        except (TimeoutError, socket.timeout) as exc:
            raise ProviderError(
                f"Ollama request timed out after {self._timeout_seconds}s"
            ) from exc
        except OSError as exc:
            raise ProviderError(
                f"Ollama network error ({self._host}:{self._port}): {exc}. "
                "Check that 'ollama serve' is running."
            ) from exc
        finally:
            conn.close()

    def fetch_model_digest(self) -> str:
        """Query ``/api/tags`` once to record the exact model digest when available."""
        if self._digest_fetched:
            return self.model_version
        self._digest_fetched = True
        try:
            status, data = self._http_json("GET", "/api/tags")
        except ProviderError:
            self.digest_note = "digest unavailable; recorded tag only"
            return self.model_version
        if status == 200:
            models = data.get("models")
            if isinstance(models, list):
                for entry in models:
                    if isinstance(entry, dict) and entry.get("name") == self.model_id:
                        digest = entry.get("digest")
                        if isinstance(digest, str) and digest:
                            self.model_version = f"{self.model_id}@{digest[:16]}"
                            self.digest_note = None
                            return self.model_version
        self.digest_note = "digest unavailable; recorded tag only"
        return self.model_version

    def complete(self, request: ModelRequest) -> ModelResponse:
        """POST to ``/api/chat`` with explicit ``num_ctx``, overflow checks, and usage mapping."""
        est_in = estimate_tokens(request.system) + sum(
            estimate_tokens(m.content) for m in request.messages
        )
        max_out = min(request.max_output_tokens, self._num_predict)
        if est_in + max_out > self._num_ctx:
            raise ContextTooLarge(
                f"Estimated prompt ({est_in}) + output reserve ({max_out}) exceeds num_ctx ({self._num_ctx})",
                estimated_tokens=est_in,
                num_ctx=self._num_ctx,
            )

        messages: list[dict[str, str]] = []
        if request.system:
            messages.append({"role": "system", "content": request.system})
        for msg in request.messages:
            messages.append({"role": msg.role, "content": msg.content})

        payload: dict[str, object] = {
            "model": self.model_id,
            "stream": False,
            "think": self._requested_think,
            "messages": messages,
            "options": {
                "temperature": 0,
                "seed": self._seed,
                "num_ctx": self._num_ctx,
                "num_predict": max_out,
            },
        }
        if request.response_schema is not None:
            payload["format"] = request.response_schema.model_json_schema()

        t0 = time.monotonic()
        status, data = self._http_json("POST", "/api/chat", payload)
        latency = max(0.0, time.monotonic() - t0)

        if status == 404:
            raise ProviderError(
                f"Model '{self.model_id}' is not available in Ollama. "
                f"Pull it with: ollama pull {self.model_id}"
            )
        if status >= 400:
            err_text = str(data.get("error", f"HTTP {status}"))
            if "not found" in err_text.lower():
                raise ProviderError(
                    f"Model '{self.model_id}' is not pulled ({err_text}). "
                    f"Run: ollama pull {self.model_id}"
                )
            raise ProviderError(f"Ollama HTTP {status}: {err_text}")

        msg_obj = data.get("message")
        text = ""
        if isinstance(msg_obj, dict) and isinstance(msg_obj.get("content"), str):
            text = msg_obj["content"]

        # Detect if the server ignored think=False and emitted reasoning tags.
        if not self._requested_think and _THINK_TAG_RE.search(text):
            self.effective_think = True

        prompt_tokens_raw = data.get("prompt_eval_count")
        eval_tokens_raw = data.get("eval_count")
        prompt_tokens = int(prompt_tokens_raw) if isinstance(prompt_tokens_raw, int) else 0
        eval_tokens = int(eval_tokens_raw) if isinstance(eval_tokens_raw, int) else 0

        load_ns = data.get("load_duration")
        p_eval_ns = data.get("prompt_eval_duration")
        eval_ns = data.get("eval_duration")
        self.last_load_duration_s = (int(load_ns) / 1e9) if isinstance(load_ns, int) else 0.0
        self.last_prompt_eval_duration_s = (int(p_eval_ns) / 1e9) if isinstance(p_eval_ns, int) else 0.0
        self.last_eval_duration_s = (int(eval_ns) / 1e9) if isinstance(eval_ns, int) else 0.0
        self.last_estimated_tokens = est_in
        self.last_reported_tokens = prompt_tokens

        if prompt_tokens > 0:
            if est_in > 0:
                self.last_token_ratio = prompt_tokens / est_in
            if prompt_tokens + max_out > self._num_ctx or prompt_tokens >= 0.98 * self._num_ctx:
                raise ContextTooLarge(
                    f"Server reported prompt_eval_count={prompt_tokens} near/exceeding "
                    f"num_ctx={self._num_ctx} (num_predict={max_out})",
                    estimated_tokens=est_in,
                    reported_tokens=prompt_tokens,
                    num_ctx=self._num_ctx,
                )

        if not self._digest_fetched:
            self.fetch_model_digest()

        return ModelResponse(
            text=text,
            parsed=None,
            input_tokens=prompt_tokens,
            output_tokens=eval_tokens,
            model_id=self.model_id,
            model_version=self.model_version,
            latency_seconds=latency,
            prompt_hash=compute_prompt_hash(request),
        )
