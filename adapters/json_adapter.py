"""Generic JSON and JSONL adapter (also handles SqliteReadOnlySource JSON output)."""

from __future__ import annotations

import json
from collections import deque
from typing import Any

from adapters.base import EvidenceDraft, extract_byte_offset, is_binary_text
from adapters.timestamps import parse_timestamp_value_detailed
from broker.sources import RetrievalResult

MAX_JSON_RECORDS = 50
_MAX_METADATA_DEPTH = 3

_TIMESTAMP_KEYS = frozenset(
    {"timestamp", "time", "ts", "@timestamp", "created_at", "eventtime", "event_time"}
)
_COMPONENT_KEYS = frozenset(
    {"component", "service", "job", "dag_id", "logger", "table", "resource", "resourcename"}
)
_SEVERITY_KEYS = frozenset({"severity", "level", "log_level", "priority"})
_ACTOR_KEYS = frozenset({"principalemail", "user", "actor", "caller", "author", "email"})
_ACTION_KEYS = frozenset({"methodname", "action", "event", "event_name", "operation"})
_STATUS_KEYS = frozenset({"status", "state", "outcome", "result_status", "run_state"})


def _extract_nested_metadata(
    record: Any,
    *,
    default_year: int,
    default_timezone: str | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Breadth-first walk up to nesting depth 3 for generic observability keys."""
    if not isinstance(record, dict):
        return None, {}

    found_ts = None
    tz_assumed: str | None = None
    tz_note: str | None = None
    tz_error: str | None = None
    meta: dict[str, Any] = {}

    queue: deque[tuple[dict[str, Any], int]] = deque([(record, 0)])
    while queue:
        node, depth = queue.popleft()
        for key, value in node.items():
            low = str(key).lower()
            if found_ts is None and low in _TIMESTAMP_KEYS:
                parsed = parse_timestamp_value_detailed(
                    value,
                    default_year=default_year,
                    default_timezone=default_timezone,
                )
                if parsed is not None:
                    found_ts = parsed.dt
                    tz_assumed = parsed.timezone_assumed
                    tz_note = parsed.timezone_note
                    tz_error = parsed.timezone_error
            if "component" not in meta and low in _COMPONENT_KEYS and isinstance(value, str):
                meta["component"] = value
            if "severity" not in meta and low in _SEVERITY_KEYS and isinstance(value, str):
                meta["severity"] = value
            if "actor" not in meta and low in _ACTOR_KEYS and isinstance(value, str):
                meta["actor"] = value
            if "action" not in meta and low in _ACTION_KEYS and isinstance(value, str):
                meta["action"] = value
            if "status" not in meta and low in _STATUS_KEYS and isinstance(value, str):
                meta["status"] = value
            if depth + 1 <= _MAX_METADATA_DEPTH and isinstance(value, dict):
                queue.append((value, depth + 1))

    if tz_assumed is not None:
        meta["timezone_assumed"] = tz_assumed
    if tz_note is not None:
        meta["timezone_note"] = tz_note
    if tz_error is not None:
        meta["timezone_error"] = tz_error
    return found_ts, meta


class JsonAdapter:
    """Sniffs and parses JSON objects, JSON arrays (including SQL rows), and JSONL."""

    name = "json"

    def __init__(
        self,
        *,
        max_records: int = MAX_JSON_RECORDS,
        default_year: int = 2026,
        default_timezone: str | None = None,
    ) -> None:
        self._max_records = max_records
        self._default_year = default_year
        self._default_timezone = default_timezone

    def score(self, reference: str, text: str) -> float:
        stripped = text.strip()
        if not stripped or is_binary_text(text):
            return 0.0
        if stripped[0] in "{[":
            try:
                json.loads(stripped)
                return 0.9
            except (ValueError, RecursionError, MemoryError):
                pass
        non_empty = [line.strip() for line in stripped.splitlines() if line.strip()]
        if non_empty:
            parsed_lines = 0
            for line in non_empty[:10]:
                if line.startswith("{") and line.endswith("}"):
                    try:
                        json.loads(line)
                        parsed_lines += 1
                    except (ValueError, RecursionError, MemoryError):
                        pass
            if parsed_lines == min(len(non_empty), 10):
                return 0.9
            if parsed_lines >= 2:
                return 0.75
        base = reference.lower().split("[")[0].strip()
        if base.endswith((".json", ".jsonl", ".ndjson")):
            return 0.5
        return 0.0

    def _draft_for_record(
        self,
        source: str,
        reference: str,
        kind: str,
        record: Any,
        extra_meta: dict[str, Any] | None = None,
    ) -> EvidenceDraft:
        ts, meta = _extract_nested_metadata(
            record,
            default_year=self._default_year,
            default_timezone=self._default_timezone,
        )
        if extra_meta:
            meta.update(extra_meta)
        try:
            content = json.dumps(record, indent=2, sort_keys=True, ensure_ascii=False)
        except (ValueError, RecursionError):
            content = str(record)
        return EvidenceDraft(
            source=source,
            kind=kind,
            content=content,
            timestamp=ts,
            reference=reference,
            metadata=meta,
        )

    def _fallback_error(self, result: RetrievalResult, reason: str) -> list[EvidenceDraft]:
        return [
            EvidenceDraft(
                source=result.source_name,
                kind="text_chunk",
                content=result.content,
                timestamp=None,
                reference=result.reference,
                metadata={"fallback_reason": reason},
            )
        ]

    def parse(self, result: RetrievalResult) -> list[EvidenceDraft]:
        stripped = result.content.strip()
        if not stripped:
            return []

        try:
            data = json.loads(stripped)
        except (RecursionError, MemoryError) as exc:
            return self._fallback_error(result, f"json_{type(exc).__name__.lower()}")
        except ValueError:
            data = None

        if data is not None:
            is_sql = result.reference.startswith("query [rows")
            kind = "sql_row" if is_sql else "json_record"
            if isinstance(data, list):
                truncated = len(data) > self._max_records
                shown = data[: self._max_records]
                drafts: list[EvidenceDraft] = []
                for idx, item in enumerate(shown, start=1):
                    extra = {"truncated": True} if truncated and idx == len(shown) else None
                    drafts.append(
                        self._draft_for_record(
                            result.source_name,
                            f"{result.reference} [record {idx}]",
                            kind,
                            item,
                            extra,
                        )
                    )
                return drafts
            return [
                self._draft_for_record(
                    result.source_name,
                    f"{result.reference} [record 1]",
                    kind,
                    data,
                )
            ]

        # JSONL mode.
        raw_lines = [(idx, line) for idx, line in enumerate(result.content.splitlines(), start=1) if line.strip()]
        if not raw_lines:
            return []

        offset = extract_byte_offset(result.reference)
        dropped = 0
        if offset > 0 and raw_lines:
            raw_lines = raw_lines[1:]
            dropped += 1
        if result.truncated and raw_lines:
            raw_lines = raw_lines[:-1]
            dropped += 1

        records: list[tuple[int, Any]] = []
        for line_no, line in raw_lines:
            try:
                records.append((line_no, json.loads(line)))
            except (RecursionError, MemoryError) as exc:
                return self._fallback_error(result, f"jsonl_{type(exc).__name__.lower()}")
            except ValueError:
                continue

        if not records:
            return self._fallback_error(result, "json_parse_error")

        truncated = len(records) > self._max_records
        shown = records[: self._max_records]
        drafts = []
        for idx, (line_no, rec) in enumerate(shown, start=1):
            extra: dict[str, Any] = {}
            if dropped:
                extra["partial_records_dropped"] = dropped
            if truncated and idx == len(shown):
                extra["truncated"] = True
            drafts.append(
                self._draft_for_record(
                    result.source_name,
                    f"{result.reference} [line {line_no}]",
                    "jsonl_record",
                    rec,
                    extra or None,
                )
            )
        return drafts
