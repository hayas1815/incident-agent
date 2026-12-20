"""Provider-independent governed model client framework."""

VERSION = "0.1.0"

from llm.client import GovernedClient, ModelClient, ReplayModel, ScriptedModel
from llm.prompting import (
    UNTRUSTED_DATA_NOTICE,
    build_untrusted_block,
    hash_text,
    load_prompt_template,
    wrap_derived_text,
)
from llm.types import (
    BudgetExceeded,
    EgressBlocked,
    GovernedConfig,
    InvalidModelOutput,
    LLMBudget,
    LLMError,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    ProviderError,
    PurposeUsage,
    UsageMeter,
    estimate_tokens,
)

__all__ = [
    "VERSION",
    "BudgetExceeded",
    "EgressBlocked",
    "GovernedClient",
    "GovernedConfig",
    "InvalidModelOutput",
    "LLMBudget",
    "LLMError",
    "ModelClient",
    "ModelMessage",
    "ModelRequest",
    "ModelResponse",
    "ProviderError",
    "PurposeUsage",
    "ReplayModel",
    "ScriptedModel",
    "UNTRUSTED_DATA_NOTICE",
    "UsageMeter",
    "build_untrusted_block",
    "estimate_tokens",
    "hash_text",
    "load_prompt_template",
    "wrap_derived_text",
]
