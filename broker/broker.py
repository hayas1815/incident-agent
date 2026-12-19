"""Single read-only broker dispatcher with allowlist, budget, and masked audit log."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from agent.schemas import UtcDatetime
from broker.sources import (
    BlockedOperation,
    BudgetExceeded,
    Clock,
    ReadOnlySource,
    RetrievalResult,
    SqlReadOnlySource,
    default_utc_clock,
)
from safety.masker import MaskSession, mask_text, mask_value

ALLOWED_VERBS: frozenset[str] = frozenset({"list", "read", "search", "query"})

_VERB_ARG_SPECS: dict[str, dict[str, tuple[tuple[type, ...], bool]]] = {
    "list": {
        "path": ((str,), False),
    },
    "read": {
        "path": ((str,), True),
        "offset": ((int,), False),
        "max_bytes": ((int, type(None)), False),
    },
    "search": {
        "query": ((str, list), True),
        "path": ((str,), False),
    },
    "query": {
        "sql": ((str,), True),
    },
}


class AuditEntry(BaseModel):
    """Immutable audit record for every broker attempt (allowed, blocked, or error)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    seq: int
    timestamp: UtcDatetime
    verb: str
    source: str
    arguments: dict[str, Any]
    outcome: Literal["allowed", "blocked", "error"]
    reason: str


class ReadOnlyBroker:
    """Single entry point enforcing read-only verbs, arg allowlists, budgets, and auditing."""

    def __init__(
        self,
        sources: dict[str, ReadOnlySource],
        mask_session: MaskSession,
        *,
        max_calls: int = 100,
        max_bytes_per_call: int = 65_536,
        clock: Clock | None = None,
    ) -> None:
        if max_calls < 0:
            raise ValueError("max_calls must be >= 0")
        if max_bytes_per_call < 0:
            raise ValueError("max_bytes_per_call must be >= 0")
        self._sources: dict[str, ReadOnlySource] = dict(sources)
        self._mask_session = mask_session
        self._max_calls = max_calls
        self._max_bytes_per_call = max_bytes_per_call
        self._clock: Clock = clock or default_utc_clock
        self._audit: list[AuditEntry] = []
        self._seq = 0
        self._tool_call_count = 0
        self._allowed_count = 0
        self._blocked_count = 0
        self._error_count = 0

    def _now(self) -> datetime:
        ts = self._clock()
        if ts.tzinfo is None or ts.utcoffset() is None:
            raise ValueError("clock must return a timezone-aware datetime")
        return ts.astimezone(timezone.utc)

    def _record(
        self,
        verb: str,
        source: str,
        masked_args: dict[str, Any],
        outcome: Literal["allowed", "blocked", "error"],
        reason: str,
    ) -> None:
        self._seq += 1
        masked_reason, _ = mask_text(reason, self._mask_session)
        self._audit.append(
            AuditEntry(
                seq=self._seq,
                timestamp=self._now(),
                verb=verb,
                source=source,
                arguments=masked_args,
                outcome=outcome,
                reason=masked_reason,
            )
        )
        if outcome == "allowed":
            self._allowed_count += 1
        elif outcome == "blocked":
            self._blocked_count += 1
        else:
            self._error_count += 1

    def _validate_args(self, verb: str, args: dict[str, Any]) -> None:
        spec = _VERB_ARG_SPECS[verb]
        unknown = sorted(set(args) - set(spec))
        if unknown:
            raise BlockedOperation(
                f"Disallowed argument(s) for verb '{verb}': {', '.join(unknown)}"
            )
        for name, (allowed_types, required) in spec.items():
            if name not in args:
                if required:
                    raise BlockedOperation(
                        f"Missing required argument '{name}' for verb '{verb}'"
                    )
                continue
            val = args[name]
            # bool is a subclass of int; never accept bool where int is expected.
            if isinstance(val, bool) and int in allowed_types:
                raise BlockedOperation(
                    f"Invalid type for argument '{name}' in verb '{verb}': bool not allowed"
                )
            if not isinstance(val, allowed_types):
                raise BlockedOperation(
                    f"Invalid type for argument '{name}' in verb '{verb}': {type(val).__name__}"
                )
        if verb == "search":
            q = args["query"]
            if isinstance(q, list) and not all(isinstance(t, str) for t in q):
                raise BlockedOperation("search 'query' list must contain only strings")
        if verb == "read":
            offset = args.get("offset", 0)
            if offset < 0:
                raise BlockedOperation("read 'offset' must be >= 0")
            max_bytes = args.get("max_bytes")
            if max_bytes is not None and max_bytes < 0:
                raise BlockedOperation("read 'max_bytes' must be >= 0")

    def call(self, verb: str, source: str, **args: Any) -> RetrievalResult:
        """Dispatch an allowlisted read-only call and record it in the audit log."""
        masked_args, _ = mask_value(args, self._mask_session)

        if verb not in ALLOWED_VERBS:
            reason = f"Disallowed verb: {verb}"
            self._record(verb, source, masked_args, "blocked", reason)
            raise BlockedOperation(reason)

        src = self._sources.get(source)
        if src is None:
            reason = f"Unknown source: {source}"
            self._record(verb, source, masked_args, "blocked", reason)
            raise BlockedOperation(reason)

        if verb == "query" and not isinstance(src, SqlReadOnlySource):
            reason = f"Source '{source}' does not support read-only SQL queries"
            self._record(verb, source, masked_args, "blocked", reason)
            raise BlockedOperation(reason)

        try:
            self._validate_args(verb, args)
        except BlockedOperation as exc:
            self._record(verb, source, masked_args, "blocked", str(exc))
            raise

        if self._tool_call_count >= self._max_calls:
            reason = f"Call budget exceeded (max_calls={self._max_calls})"
            self._record(verb, source, masked_args, "blocked", reason)
            raise BudgetExceeded(reason)

        effective_max_bytes: int | None = None
        if verb == "read":
            requested = args.get("max_bytes")
            if requested is not None and requested > self._max_bytes_per_call:
                reason = (
                    f"Byte budget exceeded (requested={requested}, "
                    f"max_bytes_per_call={self._max_bytes_per_call})"
                )
                self._record(verb, source, masked_args, "blocked", reason)
                raise BudgetExceeded(reason)
            effective_max_bytes = (
                self._max_bytes_per_call if requested is None else requested
            )

        self._tool_call_count += 1
        try:
            if verb == "list":
                result = src.list(path=args.get("path", ""))
            elif verb == "read":
                result = src.read(
                    path=args["path"],
                    offset=args.get("offset", 0),
                    max_bytes=effective_max_bytes,
                )
            elif verb == "search":
                result = src.search(
                    query=args["query"],
                    path=args.get("path", ""),
                )
            else:
                result = src.query(sql=args["sql"])
        except BlockedOperation as exc:
            self._record(verb, source, masked_args, "blocked", str(exc))
            raise
        except Exception as exc:
            self._record(verb, source, masked_args, "error", f"{type(exc).__name__}: {exc}")
            raise

        content_bytes = result.content.encode("utf-8")
        if len(content_bytes) > self._max_bytes_per_call:
            capped = content_bytes[: self._max_bytes_per_call].decode(
                "utf-8", errors="replace"
            )
            result = RetrievalResult.model_validate(
                {**result.model_dump(), "content": capped, "truncated": True}
            )

        self._record(verb, source, masked_args, "allowed", "ok")
        return result

    def audit_log(self) -> tuple[AuditEntry, ...]:
        """Return an immutable snapshot of the audit log."""
        return tuple(self._audit)

    @property
    def tool_call_count(self) -> int:
        return self._tool_call_count

    @property
    def allowed_count(self) -> int:
        return self._allowed_count

    @property
    def blocked_count(self) -> int:
        return self._blocked_count

    @property
    def error_count(self) -> int:
        return self._error_count

    def tool_schemas(self) -> list[dict[str, Any]]:
        """Return model-facing tool definitions containing ONLY read-only verbs."""
        return [
            {
                "name": "list",
                "description": "List entries inside a read-only source path.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "source": {"type": "string"},
                        "path": {"type": "string", "default": ""},
                    },
                    "required": ["source"],
                    "additionalProperties": False,
                },
            },
            {
                "name": "read",
                "description": "Read a byte range from a read-only source path.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "source": {"type": "string"},
                        "path": {"type": "string"},
                        "offset": {"type": "integer", "minimum": 0, "default": 0},
                        "max_bytes": {"type": "integer", "minimum": 0},
                    },
                    "required": ["source", "path"],
                    "additionalProperties": False,
                },
            },
            {
                "name": "search",
                "description": "Search literally (case-insensitive) inside a read-only source.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "source": {"type": "string"},
                        "query": {
                            "oneOf": [
                                {"type": "string"},
                                {"type": "array", "items": {"type": "string"}},
                            ]
                        },
                        "path": {"type": "string", "default": ""},
                    },
                    "required": ["source", "query"],
                    "additionalProperties": False,
                },
            },
            {
                "name": "query",
                "description": "Run a validated read-only SELECT SQL query on a SQL source.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "source": {"type": "string"},
                        "sql": {"type": "string"},
                    },
                    "required": ["source", "sql"],
                    "additionalProperties": False,
                },
            },
        ]
