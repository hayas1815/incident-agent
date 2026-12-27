"""Governed provider-independent model client, offline doubles, and replay store."""

from __future__ import annotations

import json
import re
import time
from collections import deque
from pathlib import Path
from typing import Any, Callable, Protocol, Sequence, runtime_checkable

from pydantic import BaseModel, ValidationError

from agent.schemas import UsageRecord
from llm.prompting import hash_text
from llm.types import (
    BudgetExceeded,
    EgressBlocked,
    GovernedConfig,
    InvalidModelOutput,
    LLMBudget,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    ProviderError,
    PurposeUsage,
    UsageMeter,
    estimate_tokens,
)
from safety.masker import MaskSession, mask_text, mask_value

_CODE_FENCE_RE = re.compile(
    r"^\s*```(?:json)?\s*\r?\n(.*?)\r?\n```\s*$",
    re.DOTALL | re.IGNORECASE,
)
_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


def compute_prompt_hash(request: ModelRequest) -> str:
    """Compute a deterministic SHA-256 hash over system, messages, purpose, and JSON schema."""
    schema_obj = (
        request.response_schema.model_json_schema()
        if request.response_schema is not None
        else None
    )
    payload = {
        "system": request.system,
        "messages": [m.model_dump() for m in request.messages],
        "purpose": request.purpose,
        "response_schema": schema_obj,
    }
    return hash_text(json.dumps(payload, sort_keys=True, ensure_ascii=False))


def validate_endpoint_host(host: str | None) -> str | None:
    """Validate and lowercase a bare hostname/IP (no scheme, path, whitespace, or ``@``)."""
    if host is None:
        return None
    if not host or any(ch.isspace() for ch in host):
        return None
    if "://" in host or "/" in host or "\\" in host or "@" in host or "?" in host or "#" in host:
        return None
    return host.lower()


_validate_endpoint_host = validate_endpoint_host


def _extract_json_text(text: str) -> str:
    cleaned = _THINK_BLOCK_RE.sub("", text).strip()
    match = _CODE_FENCE_RE.match(cleaned)
    if match:
        return match.group(1).strip()
    return cleaned


def _format_retry_message(exc: Exception) -> str:
    """Build a safe retry message using only fixed text, error locations, and error types."""
    if isinstance(exc, ValidationError):
        items = []
        for err in exc.errors():
            loc = ".".join(str(part) for part in err.get("loc", ())) or "<root>"
            err_type = str(err.get("type", "validation_error"))
            items.append(f"{loc}: {err_type}")
        details = "; ".join(items[:10])
    else:
        details = f"<root>: {type(exc).__name__}"
    return (
        "Your previous response did not match the required JSON schema. "
        f"Validation errors (location: type): {details}. "
        "Return only valid JSON matching the schema."
    )


@runtime_checkable
class ModelClient(Protocol):
    """Minimal provider-independent model client interface."""

    is_offline: bool
    model_id: str
    model_version: str
    endpoint_host: str | None

    def complete(self, request: ModelRequest) -> ModelResponse:
        ...


class ScriptedModel:
    """Offline model returning queued responses or outputs from a callable."""

    def __init__(
        self,
        responses: Sequence[str | ModelResponse] | Callable[[ModelRequest], str | ModelResponse],
        *,
        model_id: str = "scripted",
        model_version: str = "1.0",
    ) -> None:
        self.is_offline = True
        self.model_id = model_id
        self.model_version = model_version
        self.endpoint_host: str | None = None
        self._callable = responses if callable(responses) else None
        self._queue: deque[str | ModelResponse] = (
            deque() if callable(responses) else deque(responses)
        )

    def complete(self, request: ModelRequest) -> ModelResponse:
        p_hash = compute_prompt_hash(request)
        if self._callable is not None:
            item = self._callable(request)
        else:
            if not self._queue:
                raise ProviderError("ScriptedModel queue is empty")
            item = self._queue.popleft()

        if isinstance(item, ModelResponse):
            return item.model_copy(update={"prompt_hash": p_hash})
        return ModelResponse(
            text=item,
            parsed=None,
            input_tokens=0,
            output_tokens=0,
            model_id=self.model_id,
            model_version=self.model_version,
            latency_seconds=0.0,
            prompt_hash=p_hash,
        )


REPLAY_FORMAT_VERSION = 1


def _canonical_json(payload: Any) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _responses_digest(responses: dict[str, Any]) -> str:
    import hashlib

    return hashlib.sha256(_canonical_json(responses).encode("utf-8")).hexdigest()


class ReplayModel:
    """Versioned record/replay offline model keyed by ``prompt_hash``.

    New recordings use an envelope with manifest metadata and a response digest.
    Legacy flat ``{prompt_hash: response}`` files remain readable.
    """

    def __init__(
        self,
        path: str | Path,
        *,
        mode: str = "replay",
        inner: ModelClient | None = None,
        model_id: str = "replay",
        model_version: str = "1.0",
        manifest: dict[str, Any] | None = None,
        expected_manifest: dict[str, Any] | None = None,
        allow_manifest_mismatch: bool = False,
    ) -> None:
        if mode not in ("record", "replay"):
            raise ValueError(f"Unsupported ReplayModel mode: {mode!r}")
        if mode == "record" and inner is None:
            raise ValueError("ReplayModel in record mode requires an inner client")
        self._path = Path(path)
        self._mode = mode
        self._inner = inner
        self._manifest = manifest
        self._envelope = False
        self._envelope_manifest: dict[str, Any] | None = None
        self._responses_sha256: str | None = None
        self.is_offline = True if mode == "replay" else inner.is_offline  # type: ignore[union-attr]
        self.model_id = model_id if mode == "replay" else inner.model_id  # type: ignore[union-attr]
        self.model_version = model_version if mode == "replay" else inner.model_version  # type: ignore[union-attr]
        self.endpoint_host: str | None = None if mode == "replay" else inner.endpoint_host  # type: ignore[union-attr]
        self._store: dict[str, dict[str, Any]] = {}
        if self._path.is_file():
            self._load_file()
            if mode == "replay" and self._envelope_manifest is not None and expected_manifest is not None:
                if not allow_manifest_mismatch and _canonical_json(
                    self._envelope_manifest
                ) != _canonical_json(expected_manifest):
                    raise ProviderError(
                        "Replay manifest mismatch: bundle, config, model, seed, or "
                        "prompt templates differ from the recorded run"
                    )

    def _load_file(self) -> None:
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ProviderError(f"Replay file is unreadable: {exc}") from exc
        if not isinstance(raw, dict):
            raise ProviderError("Replay file must contain a JSON object")
        if "replay_format_version" in raw:
            version = raw.get("replay_format_version")
            if version != REPLAY_FORMAT_VERSION:
                raise ProviderError(f"Unsupported replay format version: {version!r}")
            responses = raw.get("responses")
            if not isinstance(responses, dict):
                raise ProviderError("Replay envelope responses must be an object")
            digest = raw.get("responses_sha256")
            if digest is not None:
                if not isinstance(digest, str) or digest != _responses_digest(responses):
                    raise ProviderError("Replay file response digest mismatch (tampered)")
            self._envelope = True
            self._envelope_manifest = raw.get("manifest")
            self._responses_sha256 = digest if isinstance(digest, str) else None
            self._store = responses
            model = raw.get("model")
            if self._mode == "replay" and isinstance(model, dict):
                self.model_id = str(model.get("model_id") or self.model_id)
                self.model_version = str(model.get("model_version") or self.model_version)
            return
        # Legacy flat store.
        self._store = raw

    def _write_envelope(self) -> None:
        responses = dict(sorted(self._store.items()))
        payload: dict[str, Any] = {
            "replay_format_version": REPLAY_FORMAT_VERSION,
            "model": {
                "model_id": self.model_id,
                "model_version": self.model_version,
            },
            "responses_sha256": _responses_digest(responses),
            "responses": responses,
        }
        if self._manifest is not None:
            payload["manifest"] = self._manifest
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_name(f".{self._path.name}.tmp")
        tmp.write_text(
            json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        tmp.replace(self._path)

    def complete(self, request: ModelRequest) -> ModelResponse:
        p_hash = compute_prompt_hash(request)
        if self._mode == "replay":
            entry = self._store.get(p_hash)
            if entry is None:
                raise ProviderError(
                    f"ReplayModel missing recorded entry for prompt_hash={p_hash}"
                )
            try:
                return ModelResponse.model_validate(entry)
            except Exception as exc:
                raise ProviderError(f"Replay entry is invalid: {exc}") from exc

        assert self._inner is not None
        resp = self._inner.complete(request)
        stored = resp.model_copy(update={"prompt_hash": p_hash})
        self._store[p_hash] = stored.model_dump(mode="json", exclude={"parsed"})
        self._write_envelope()
        return stored


class GovernedClient:
    """Wrapper enforcing egress guard, budget governor, output masking, and schema validation."""

    def __init__(
        self,
        client: ModelClient,
        mask_session: MaskSession,
        *,
        config: GovernedConfig | None = None,
        budget: LLMBudget | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._client = client
        self._mask_session = mask_session
        self._config = config or GovernedConfig()
        self._budget = budget or LLMBudget()
        self._clock: Callable[[], float] = clock or time.monotonic
        self._start_time = self._clock()
        self._meter = UsageMeter()
        self._system_prompt_hashes: list[str] = []
        self._seen_system_hashes: set[str] = set()

    def _snapshot_meter(self) -> UsageMeter:
        return UsageMeter.model_validate(self._meter.model_dump())

    def _check_egress(self, request: ModelRequest) -> None:
        if not self._client.is_offline:
            if not self._config.egress_enabled:
                self._meter.blocked_egress_count += 1
                raise EgressBlocked("Remote egress is disabled (egress_enabled=False)")
            host = _validate_endpoint_host(self._client.endpoint_host)
            allowed = {
                norm
                for h in self._config.allowed_hosts
                if (norm := _validate_endpoint_host(h)) is not None
            }
            if host is None or host not in allowed:
                self._meter.blocked_egress_count += 1
                raise EgressBlocked(
                    f"Endpoint host {self._client.endpoint_host!r} is invalid or not in allowed_hosts"
                )

        # Ensure neither system nor any message contains unmasked sensitive data.
        _, sys_count = mask_text(request.system, self._mask_session)
        if sys_count > 0:
            self._meter.blocked_egress_count += 1
            raise EgressBlocked("Unmasked sensitive data detected in system prompt")
        for msg in request.messages:
            _, msg_count = mask_text(msg.content, self._mask_session)
            if msg_count > 0:
                self._meter.blocked_egress_count += 1
                raise EgressBlocked("Unmasked sensitive data detected in message content")

    def _check_budget_before(self, request: ModelRequest) -> int:
        elapsed = max(0.0, self._clock() - self._start_time)
        if elapsed >= self._budget.max_wall_clock_seconds:
            raise BudgetExceeded(
                f"Wall-clock budget exceeded ({elapsed:.2f}s >= {self._budget.max_wall_clock_seconds:.2f}s)",
                self._snapshot_meter(),
            )
        if self._meter.calls >= self._budget.max_calls:
            raise BudgetExceeded(
                f"Call budget exceeded ({self._meter.calls} >= {self._budget.max_calls})",
                self._snapshot_meter(),
            )
        est_in = estimate_tokens(request.system) + sum(
            estimate_tokens(m.content) for m in request.messages
        )
        if self._meter.input_tokens + est_in > self._budget.max_input_tokens:
            raise BudgetExceeded(
                f"Input token budget exceeded ({self._meter.input_tokens + est_in} > {self._budget.max_input_tokens})",
                self._snapshot_meter(),
            )
        if self._meter.output_tokens >= self._budget.max_output_tokens:
            raise BudgetExceeded(
                f"Output token budget exceeded ({self._meter.output_tokens} >= {self._budget.max_output_tokens})",
                self._snapshot_meter(),
            )
        return est_in

    def _record_system_hash(self, system_prompt: str) -> None:
        digest = hash_text(system_prompt)
        if digest not in self._seen_system_hashes:
            self._seen_system_hashes.add(digest)
            self._system_prompt_hashes.append(digest)

    def _mask_response(self, resp: ModelResponse) -> ModelResponse:
        masked_text, text_cnt = mask_text(resp.text, self._mask_session)
        parsed_cnt = 0
        masked_parsed = resp.parsed
        if resp.parsed is not None:
            if isinstance(resp.parsed, BaseModel):
                masked_dict, parsed_cnt = mask_value(
                    resp.parsed.model_dump(), self._mask_session
                )
                masked_parsed = type(resp.parsed).model_validate(masked_dict)
            else:
                masked_parsed, parsed_cnt = mask_value(resp.parsed, self._mask_session)
        self._meter.masked_response_count += text_cnt + parsed_cnt
        return resp.model_copy(update={"text": masked_text, "parsed": masked_parsed})

    def _invoke_once(self, request: ModelRequest) -> ModelResponse:
        self._check_egress(request)
        est_in = self._check_budget_before(request)
        self._record_system_hash(request.system)

        p_hash = compute_prompt_hash(request)
        t0 = self._clock()
        raw_resp = self._client.complete(request)
        latency = raw_resp.latency_seconds or max(0.0, self._clock() - t0)

        in_tokens = raw_resp.input_tokens if raw_resp.input_tokens > 0 else est_in
        out_tokens = (
            raw_resp.output_tokens
            if raw_resp.output_tokens > 0
            else estimate_tokens(raw_resp.text)
        )

        self._meter.calls += 1
        self._meter.input_tokens += in_tokens
        self._meter.output_tokens += out_tokens
        self._meter.total_latency_seconds += latency

        pu = self._meter.by_purpose.get(request.purpose) or PurposeUsage()
        pu.calls += 1
        pu.input_tokens += in_tokens
        pu.output_tokens += out_tokens
        pu.latency_seconds += latency
        self._meter.by_purpose[request.purpose] = pu

        enriched = raw_resp.model_copy(
            update={
                "input_tokens": in_tokens,
                "output_tokens": out_tokens,
                "latency_seconds": latency,
                "prompt_hash": p_hash,
            }
        )
        return self._mask_response(enriched)

    def complete(self, request: ModelRequest) -> ModelResponse:
        """Execute ``request`` under egress guard, budget governor, masking, and schema validation."""
        resp = self._invoke_once(request)
        if request.response_schema is None:
            return resp

        try:
            data = json.loads(_extract_json_text(resp.text))
            parsed = request.response_schema.model_validate(data)
            return resp.model_copy(update={"parsed": parsed})
        except (ValueError, ValidationError) as first_exc:
            retry_msg = _format_retry_message(first_exc)
            retry_req = request.model_copy(
                update={
                    "messages": [
                        *request.messages,
                        ModelMessage(role="user", content=retry_msg),
                    ]
                }
            )
            retry_resp = self._invoke_once(retry_req)
            try:
                data2 = json.loads(_extract_json_text(retry_resp.text))
                parsed2 = request.response_schema.model_validate(data2)
                return retry_resp.model_copy(update={"parsed": parsed2})
            except (ValueError, ValidationError) as second_exc:
                raise InvalidModelOutput(
                    f"Structured output failed validation after retry: {type(second_exc).__name__}"
                ) from second_exc

    @property
    def usage(self) -> UsageMeter:
        return self._snapshot_meter()

    def run_manifest(self) -> dict[str, Any]:
        """Return a deterministic manifest with no timestamps, no API keys, and no incident text."""
        from llm import VERSION

        manifest: dict[str, Any] = {
            "model_id": self._client.model_id,
            "model_version": self._client.model_version,
            "temperature": self._config.temperature,
            "seed": self._config.seed,
            "determinism_note": (
                "Determinism relies on temperature 0, replay, and verification, "
                "not on provider seed support."
            ),
            "prompt_hashes": list(self._system_prompt_hashes),
            "config": {
                "egress_enabled": self._config.egress_enabled,
                "allowed_hosts": list(self._config.allowed_hosts),
                **dict(sorted(self._config.extra_config.items())),
            },
            "llm_version": VERSION,
        }
        think_val = getattr(self._client, "effective_think", None)
        if think_val is not None:
            manifest["think"] = think_val
        ratio_val = getattr(self._client, "last_token_ratio", None)
        if ratio_val is not None:
            manifest["token_calibration_ratio"] = round(float(ratio_val), 4)
        return manifest

    def to_usage_record(self, *, tool_calls: int = 0) -> UsageRecord:
        """Build an ``agent.schemas.UsageRecord`` from the meter and manifest."""
        return UsageRecord(
            model=self._client.model_id,
            version=self._client.model_version,
            prompt_hashes=list(self._system_prompt_hashes),
            seed=self._config.seed,
            config=self.run_manifest()["config"],
            input_tokens=self._meter.input_tokens,
            output_tokens=self._meter.output_tokens,
            tool_calls=tool_calls,
            wall_clock_seconds=max(0.0, self._clock() - self._start_time),
        )
