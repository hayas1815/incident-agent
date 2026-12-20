from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from pydantic import BaseModel

from llm.client import GovernedClient
from llm.openai_compatible_client import OpenAICompatibleClient
from llm.types import (
    ContextTooLarge,
    EgressBlocked,
    GovernedConfig,
    ModelMessage,
    ModelRequest,
    ProviderError,
)
from safety.masker import MaskSession


class _Out(BaseModel):
    label: str
    score: int


def _start_fake_openai(state: dict):
    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8")
            state["last_auth"] = self.headers.get("Authorization")
            state["last_body"] = json.loads(raw)
            body = {
                "choices": [
                    {"message": {"content": '{"label": "ok", "score": 4}'}}
                ],
                "usage": {"prompt_tokens": 18, "completion_tokens": 9},
            }
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(body).encode("utf-8"))

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{port}"


def _req(content: str = "hello") -> ModelRequest:
    return ModelRequest(
        system="Return JSON only.",
        messages=[ModelMessage(role="user", content=content)],
        response_schema=_Out,
        purpose="test",
    )


def test_openai_compatible_client_auth_usage_and_no_key_leak(monkeypatch):
    fake_key = "fake-env-api-key-value-123"
    monkeypatch.setenv("TEST_OAI_KEY", fake_key)
    state: dict = {}
    server, url = _start_fake_openai(state)
    try:
        client = OpenAICompatibleClient(
            "test-model",
            base_url=url,
            api_key_env="TEST_OAI_KEY",
            num_ctx=4096,
            num_predict=512,
        )
        gov = GovernedClient(client, MaskSession(), config=GovernedConfig(seed=3))
        resp = gov.complete(_req())
        assert resp.parsed == _Out(label="ok", score=4)
        assert state["last_auth"] == f"Bearer {fake_key}"
        assert state["last_body"]["temperature"] == 0
        assert fake_key not in json.dumps(gov.run_manifest())
        assert fake_key not in gov.to_usage_record().model_dump_json()

        # Non-loopback blocked without egress_enabled.
        remote = OpenAICompatibleClient(
            "test-model",
            base_url="https://remote.example.com",
            api_key_env="TEST_OAI_KEY",
        )
        with pytest.raises(EgressBlocked):
            GovernedClient(remote, MaskSession()).complete(_req())

        # Missing env var raises clear ProviderError.
        missing = OpenAICompatibleClient(
            "test-model",
            base_url=url,
            api_key_env="DEFINITELY_MISSING_KEY_VAR",
        )
        with pytest.raises(ProviderError, match="DEFINITELY_MISSING_KEY_VAR"):
            missing.complete(_req())

        # Context overflow check.
        tiny = OpenAICompatibleClient(
            "test-model",
            base_url=url,
            api_key_env="TEST_OAI_KEY",
            num_ctx=100,
            num_predict=50,
        )
        with pytest.raises(ContextTooLarge):
            tiny.complete(_req("x" * 300))
    finally:
        server.shutdown()
