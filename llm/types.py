"""Types, budgets, config, usage meter, and error hierarchy for llm/."""

from __future__ import annotations

import math
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

_SECRET_CONFIG_WORDS = ("api_key", "apikey", "secret", "token", "password", "credential")


def estimate_tokens(text: str) -> int:
    """Conservative token estimate: ``ceil(max(len(text), len(utf8_bytes)) / 3)``."""
    if not text:
        return 0
    return math.ceil(max(len(text), len(text.encode("utf-8"))) / 3)


class LLMError(Exception):
    """Base error for governed model client operations."""


class EgressBlocked(LLMError):
    """Raised when a prompt fails egress gating or unmasked-secret checks."""


class BudgetExceeded(LLMError):
    """Raised when an incident LLM budget limit is exhausted."""

    def __init__(self, reason: str, usage: UsageMeter) -> None:
        super().__init__(reason)
        self.reason = reason
        self.usage = usage


class InvalidModelOutput(LLMError):
    """Raised when structured output fails schema validation after retry."""


class ProviderError(LLMError):
    """Raised when a model provider or replay store fails."""


class ContextTooLarge(LLMError):
    """Raised when a prompt would exceed or appears truncated by ``num_ctx``."""

    def __init__(
        self,
        reason: str,
        *,
        estimated_tokens: int | None = None,
        reported_tokens: int | None = None,
        num_ctx: int | None = None,
    ) -> None:
        super().__init__(reason)
        self.reason = reason
        self.estimated_tokens = estimated_tokens
        self.reported_tokens = reported_tokens
        self.num_ctx = num_ctx


class ModelMessage(BaseModel):
    """Single message sent to a model client."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    role: Literal["system", "user", "assistant"]
    content: str


class ModelRequest(BaseModel):
    """Provider-independent request specification."""

    model_config = ConfigDict(extra="forbid", arbitrary_types_allowed=True)

    system: str
    messages: list[ModelMessage]
    max_output_tokens: int = Field(default=1024, ge=1)
    response_schema: type[BaseModel] | None = None
    purpose: str = "general"


class ModelResponse(BaseModel):
    """Provider-independent response payload (untrusted data until validated)."""

    model_config = ConfigDict(extra="forbid", arbitrary_types_allowed=True)

    text: str
    parsed: Any | None = None
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    model_id: str
    model_version: str
    latency_seconds: float = Field(default=0.0, ge=0.0)
    prompt_hash: str


class LLMBudget(BaseModel):
    """Per-incident governor budget limits."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    max_calls: int = Field(default=30, ge=0)
    max_input_tokens: int = Field(default=100_000, ge=0)
    max_output_tokens: int = Field(default=20_000, ge=0)
    max_wall_clock_seconds: float = Field(default=900.0, ge=0.0)


class GovernedConfig(BaseModel):
    """Governance configuration; remote egress is disabled by default."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    egress_enabled: bool = False
    allowed_hosts: tuple[str, ...] = ()
    temperature: Literal[0] = 0
    seed: int = 0
    extra_config: dict[str, Any] = Field(default_factory=dict)

    @field_validator("extra_config")
    @classmethod
    def _reject_secret_keys(cls, value: dict[str, Any]) -> dict[str, Any]:
        for key in value:
            low = str(key).lower().replace("-", "_")
            if any(word in low for word in _SECRET_CONFIG_WORDS):
                raise ValueError(f"Secret-like key not allowed in GovernedConfig.extra_config: {key!r}")
        return value


class PurposeUsage(BaseModel):
    """Per-purpose usage totals."""

    model_config = ConfigDict(extra="forbid")

    calls: int = Field(default=0, ge=0)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    latency_seconds: float = Field(default=0.0, ge=0.0)


class UsageMeter(BaseModel):
    """Total and per-purpose usage snapshot for an incident."""

    model_config = ConfigDict(extra="forbid")

    calls: int = Field(default=0, ge=0)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    total_latency_seconds: float = Field(default=0.0, ge=0.0)
    blocked_egress_count: int = Field(default=0, ge=0)
    masked_response_count: int = Field(default=0, ge=0)
    by_purpose: dict[str, PurposeUsage] = Field(default_factory=dict)
