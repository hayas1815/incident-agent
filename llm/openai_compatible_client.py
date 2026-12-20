"""Generic OpenAI-compatible /v1/chat/completions client (stdlib HTTP only)."""

from __future__ import annotations

import http.client
import json
import os
import socket
import time

from llm.client import compute_prompt_hash
from llm.ollama_client import _LOOPBACK_HOSTS, parse_and_validate_base_url
from llm.types import (
    ContextTooLarge,
    ModelRequest,
    ModelResponse,
    ProviderError,
    estimate_tokens,
)


class OpenAICompatibleClient:
    """Client for OpenAI-compatible ``/v1/chat/completions`` endpoints."""

    def __init__(
        self,
        model: str,
        *,
        base_url: str,
        api_key_env: str | None = None,
        num_ctx: int = 8192,
        num_predict: int = 1024,
        seed: int = 0,
        timeout_seconds: float = 120.0,
        supports_json_schema: bool = True,
    ) -> None:
        scheme, host, port, base_path = parse_and_validate_base_url(base_url)
        self._scheme = scheme
        self._host = host
        self._port = port
        self._base_path = base_path
        self._api_key_env = api_key_env
        self._num_ctx = num_ctx
        self._num_predict = num_predict
        self._seed = seed
        self._timeout_seconds = timeout_seconds
        self._supports_json_schema = supports_json_schema
        self.model_id = model
        self.model_version = model
        self.endpoint_host = host
        self.is_offline = host in _LOOPBACK_HOSTS
        self.last_token_ratio: float | None = None

    def _read_api_key(self) -> str | None:
        if not self._api_key_env:
            return None
        val = os.environ.get(self._api_key_env)
        if not val:
            raise ProviderError(
                f"Missing required API key environment variable: {self._api_key_env}"
            )
        return val

    def _post_chat(
        self,
        payload: dict[str, object],
        api_key: str | None,
    ) -> tuple[int, dict[str, object]]:
        conn_cls = (
            http.client.HTTPSConnection
            if self._scheme == "https"
            else http.client.HTTPConnection
        )
        conn = conn_cls(self._host, self._port, timeout=self._timeout_seconds)
        try:
            headers = {"Content-Type": "application/json"}
            if api_key is not None:
                headers["Authorization"] = f"Bearer {api_key}"
            path = f"{self._base_path}/v1/chat/completions"
            conn.request(
                "POST",
                path,
                body=json.dumps(payload).encode("utf-8"),
                headers=headers,
            )
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                data = json.loads(raw) if raw.strip() else {}
            except ValueError:
                data = {"error": raw.strip()[:200]}
            return resp.status, data if isinstance(data, dict) else {}
        except ConnectionRefusedError as exc:
            raise ProviderError(
                f"Cannot connect to OpenAI-compatible endpoint at {self._host}:{self._port}"
            ) from exc
        except (TimeoutError, socket.timeout) as exc:
            raise ProviderError(
                f"Endpoint request timed out after {self._timeout_seconds}s"
            ) from exc
        except OSError as exc:
            raise ProviderError(
                f"Endpoint network error ({self._host}:{self._port}): {exc}"
            ) from exc
        finally:
            conn.close()

    def complete(self, request: ModelRequest) -> ModelResponse:
        """Send a ``/v1/chat/completions`` request with overflow and usage checks."""
        api_key = self._read_api_key()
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
            "messages": messages,
            "temperature": 0,
            "seed": self._seed,
            "max_tokens": max_out,
        }
        if request.response_schema is not None and self._supports_json_schema:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": request.response_schema.__name__,
                    "schema": request.response_schema.model_json_schema(),
                },
            }

        t0 = time.monotonic()
        status, data = self._post_chat(payload, api_key)
        # Fallback if the server does not support structured response_format.
        if status == 400 and "response_format" in payload:
            payload.pop("response_format", None)
            status, data = self._post_chat(payload, api_key)
        latency = max(0.0, time.monotonic() - t0)

        if status >= 400:
            raise ProviderError(
                f"Endpoint HTTP {status}: {data.get('error', 'request failed')}"
            )

        text = ""
        choices = data.get("choices")
        if isinstance(choices, list) and choices:
            first = choices[0]
            if isinstance(first, dict):
                msg_obj = first.get("message")
                if isinstance(msg_obj, dict) and isinstance(msg_obj.get("content"), str):
                    text = msg_obj["content"]

        usage = data.get("usage")
        prompt_tokens = 0
        eval_tokens = 0
        if isinstance(usage, dict):
            if isinstance(usage.get("prompt_tokens"), int):
                prompt_tokens = usage["prompt_tokens"]
            if isinstance(usage.get("completion_tokens"), int):
                eval_tokens = usage["completion_tokens"]

        if prompt_tokens > 0:
            if est_in > 0:
                self.last_token_ratio = prompt_tokens / est_in
            if prompt_tokens + max_out > self._num_ctx or prompt_tokens >= 0.98 * self._num_ctx:
                raise ContextTooLarge(
                    f"Server reported prompt_tokens={prompt_tokens} near/exceeding "
                    f"num_ctx={self._num_ctx} (max_tokens={max_out})",
                    estimated_tokens=est_in,
                    reported_tokens=prompt_tokens,
                    num_ctx=self._num_ctx,
                )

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
