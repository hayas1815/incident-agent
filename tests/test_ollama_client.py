from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from pydantic import BaseModel

from llm.client import GovernedClient
from llm.ollama_client import OllamaClient, parse_and_validate_base_url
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


def _start_fake_ollama(handler_state: dict):
    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_GET(self):
            if self.path == "/api/tags":
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                body = {
                    "models": [
                        {
                            "name": "qwen3.5:4b",
                            "digest": "abcdef1234567890fedcba",
                        }
                    ]
                }
                self.wfile.write(json.dumps(body).encode("utf-8"))
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8")
            handler_state["last_body"] = json.loads(raw)
            status = handler_state.get("status", 200)
            resp = handler_state.get(
                "response",
                {
                    "message": {"content": '{"label": "ok", "score": 5}'},
                    "prompt_eval_count": 20,
                    "eval_count": 10,
                },
            )
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(resp).encode("utf-8"))

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{port}"


def _req(content: str = "hello", *, schema=_Out) -> ModelRequest:
    return ModelRequest(
        system="Return JSON only.",
        messages=[ModelMessage(role="user", content=content)],
        response_schema=schema,
        purpose="test",
    )


def test_ollama_request_body_parsing_usage_and_manifest():
    state: dict = {}
    server, url = _start_fake_ollama(state)
    try:
        client = OllamaClient("qwen3.5:4b", base_url=url, num_ctx=4096, num_predict=512, seed=7, think=False)
        gov = GovernedClient(client, MaskSession(), config=GovernedConfig(seed=7))
        resp = gov.complete(_req())

        assert resp.parsed == _Out(label="ok", score=5)
        assert resp.input_tokens == 20
        assert resp.output_tokens == 10
        body = state["last_body"]
        assert body["stream"] is False
        assert body["think"] is False
        assert body["options"]["temperature"] == 0
        assert body["options"]["seed"] == 7
        assert body["options"]["num_ctx"] == 4096
        assert body["format"]["type"] == "object"

        manifest = gov.run_manifest()
        assert manifest["model_id"] == "qwen3.5:4b"
        assert "abcdef1234567890" in manifest["model_version"]
        assert manifest["think"] is False
        assert "token_calibration_ratio" in manifest
    finally:
        server.shutdown()


def test_ollama_handles_ignored_think_and_records_effective_setting():
    state: dict = {
        "response": {
            "message": {"content": '<think>reasoning here</think>\n{"label": "ok", "score": 9}'},
            "prompt_eval_count": 20,
            "eval_count": 15,
        }
    }
    server, url = _start_fake_ollama(state)
    try:
        client = OllamaClient("qwen3.5:4b", base_url=url, think=False)
        gov = GovernedClient(client, MaskSession())
        resp = gov.complete(_req())
        assert resp.parsed == _Out(label="ok", score=9)
        assert gov.run_manifest()["think"] is True
    finally:
        server.shutdown()


def test_ollama_context_overflow_estimate_and_server_reported():
    state: dict = {}
    server, url = _start_fake_ollama(state)
    try:
        # Estimated overflow before sending.
        tiny = OllamaClient("qwen3.5:4b", base_url=url, num_ctx=100, num_predict=50)
        with pytest.raises(ContextTooLarge):
            tiny.complete(_req("x" * 300))

        # Server-reported count >= 0.98 * num_ctx (truncation signature).
        state["response"] = {
            "message": {"content": '{"label": "ok", "score": 1}'},
            "prompt_eval_count": 990,
            "eval_count": 5,
        }
        near = OllamaClient("qwen3.5:4b", base_url=url, num_ctx=1000, num_predict=10)
        with pytest.raises(ContextTooLarge):
            near.complete(_req("short"))

        # Server count BELOW conservative estimate is normal and must NOT raise.
        state["response"] = {
            "message": {"content": '{"label": "ok", "score": 2}'},
            "prompt_eval_count": 5,
            "eval_count": 5,
        }
        ok = OllamaClient("qwen3.5:4b", base_url=url, num_ctx=1000, num_predict=100)
        assert ok.complete(_req("a somewhat longer normal prompt")).input_tokens == 5
    finally:
        server.shutdown()


def test_ollama_missing_model_connection_refused_and_egress_guards():
    state: dict = {"status": 404, "response": {"error": "model not found"}}
    server, url = _start_fake_ollama(state)
    try:
        client = OllamaClient("qwen3.5:4b", base_url=url)
        with pytest.raises(ProviderError, match="ollama pull"):
            client.complete(_req())

        # Masking guard still blocks planted secret.
        gov = GovernedClient(client, MaskSession())
        with pytest.raises(EgressBlocked):
            gov.complete(_req("key=AKIAIOSFODNN7EXAMPLE"))
    finally:
        server.shutdown()

    # Non-loopback blocked without egress_enabled.
    remote = OllamaClient("qwen3.5:4b", base_url="http://remote.example.com:11434")
    assert remote.is_offline is False
    with pytest.raises(EgressBlocked):
        GovernedClient(remote, MaskSession()).complete(_req())

    # Invalid base_url values rejected.
    for bad in ("http://evil@allowed.com:11434", "http://bad host:11434", "ftp://127.0.0.1:11434"):
        with pytest.raises(ValueError):
            parse_and_validate_base_url(bad)

    # Connection refused gives helpful message.
    dead = OllamaClient("qwen3.5:4b", base_url="http://127.0.0.1:1")
    with pytest.raises(ProviderError, match="ollama serve"):
        dead.complete(_req())
