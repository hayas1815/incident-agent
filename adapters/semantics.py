"""Generic structural evidence semantics shared by adapters and agent code.

This module deliberately avoids incident-specific vocabulary, error-message
lists, table names, and expected-answer terms.  It only interprets structural
signals already present in adapter metadata (log level tokens, JSON outcome
fields, action fields, diff/CSV/config kinds).  Downstream reasoning uses these
signals instead of matching literal failure strings.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any, Iterator

_LEVEL_ALIASES = {
    "WARN": "WARN",
    "WARNING": "WARN",
    "ERROR": "ERROR",
    "FATAL": "FATAL",
    "CRITICAL": "CRITICAL",
    "INFO": "INFO",
    "DEBUG": "DEBUG",
    "TRACE": "TRACE",
}
_FAILURE_LEVELS = frozenset({"ERROR", "FATAL", "CRITICAL"})
_ANOMALY_LEVELS = frozenset({"WARN", "ERROR", "FATAL", "CRITICAL"})
_LEVEL_TOKEN_RE = re.compile(r"\b(CRITICAL|FATAL|ERROR|WARN|WARNING|INFO|DEBUG|TRACE)\b")

_SUCCESS_STATUSES = frozenset(
    {
        "success",
        "succeeded",
        "successful",
        "ok",
        "healthy",
        "completed",
        "complete",
        "passed",
        "pass",
        "resolved",
        "done",
        "normal",
    }
)
_FAILURE_STATUSES = frozenset(
    {
        "failure",
        "failed",
        "fail",
        "error",
        "errored",
        "aborted",
        "timeout",
        "timed_out",
        "delayed",
        "denied",
        "rejected",
        "unavailable",
        "crashed",
        "disabled",
    }
)
_NEUTRAL_STATUSES = frozenset(
    {
        "pending",
        "queued",
        "running",
        "started",
        "in_progress",
        "scheduled",
        "unknown",
        "none",
        "open",
        "not_started",
    }
)

_CHANGE_KINDS = frozenset({"git_commit", "config", "csv_rows", "csv_chunk"})
_COMPONENT_KEYS = frozenset(
    {"component", "service", "job", "job_name", "dag_id", "logger", "table", "resource", "resourcename", "task"}
)
_STATUS_KEYS = frozenset({"status", "state", "outcome", "result_status", "run_state"})
_SEVERITY_KEYS = frozenset({"severity", "level", "log_level", "priority"})
_ACTION_KEYS = frozenset({"methodname", "action", "event", "event_name", "operation", "change_summary"})
_AUDIT_KEYS = frozenset({"methodname", "action", "change_summary", "bindingdeltas", "protopayload"})
_SCHEMA_KEYS = frozenset({"required", "columns", "schema", "fields"})
_MESSAGE_KEYS = (
    "message",
    "errormessage",
    "error",
    "reason",
    "description",
    "detail",
    "exception",
    "summary",
)
_CHANGE_FIELD_KEYS = (
    "action",
    "methodname",
    "role",
    "status",
    "change_summary",
    "resource",
    "resourcename",
    "dataset",
)
_QUOTE_INTERESTING_KEYS = frozenset(
    {
        "action",
        "role",
        "member",
        "methodname",
        "status",
        "resource",
        "resourcename",
        "change_summary",
        "message",
        "component",
        "error",
        "outcome",
        "state",
        "task",
        "job_name",
        "description",
        "required",
        "columns",
    }
)

_LEADING_EXCERPT_RE = re.compile(
    r"^\s*(?:\d+\s*[>:|]\s*|\d+\s+(?=\[?\d{4}-\d{2}-\d{2}[T ]))"
)
_LEADING_TS_RE = re.compile(
    r"^\s*(?:\[)?\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?"
    r"(?:\s?(?:Z|[+-]\d{2}:?\d{2}))?(?:\])?\s*"
)
_LEADING_LEVEL_RE = re.compile(r"^(?:" + "|".join(_LEVEL_ALIASES) + r")\b[\s:|-]*", re.IGNORECASE)
_LEADING_COMPONENT_RE = re.compile(r"^[A-Za-z0-9_.@:/-]{2,80}\s+")
_STATUS_FIELD_RE = re.compile(
    r"(?i)\b(?:status|state|outcome|result)\s*[:=]\s*([A-Za-z][A-Za-z0-9_-]*)"
)
_HTTP_OK_RE = re.compile(r"(?i)\bHTTP(?:/\d(?:\.\d)?)?\s+2\d\d\b")
_SUCCESS_WORD_RE = re.compile(
    r"(?i)\b(?:" + "|".join(sorted(_SUCCESS_STATUSES, key=len, reverse=True)) + r")\b"
)
_MISSING_FIELD_PATTERNS = (
    re.compile(
        r"\b(?:field|column|attribute|property)\s+([A-Za-z_][A-Za-z0-9_]*)\s+"
        r"(?:not found|missing|unknown|absent)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:unknown|missing|unrecognized)\s+(?:field|column|attribute|property)\s+"
        r"([A-Za-z_][A-Za-z0-9_]*)\b",
        re.IGNORECASE,
    ),
)
_MESSAGE_FIELD_KEYS = frozenset({*_MESSAGE_KEYS, "title", "text"})

# Generic file/role suffixes stripped when matching a component name to its
# path stem. These are structural naming conventions, not incident identifiers.
_IDENTIFIER_SUFFIXES = (
    "_sql",
    "_csv",
    "_task",
    "_job",
    "_py",
    "_yaml",
    "_json",
    "_cfg",
    "_log",
    "_table",
)

# Generic administrative verb families used to classify structured action
# fields without keying on any particular incident's wording.
_CHANGE_VERB_WORDS = {
    "remove": frozenset(
        {
            "remove",
            "removed",
            "removing",
            "delete",
            "deleted",
            "deleting",
            "revoke",
            "revoked",
            "revoking",
            "disable",
            "disabled",
            "disabling",
            "deactivate",
            "deactivated",
            "deny",
            "denied",
            "drop",
            "dropped",
            "detach",
            "detached",
            "destroy",
            "destroyed",
            "purge",
            "purged",
        }
    ),
    "add": frozenset(
        {
            "add",
            "added",
            "adding",
            "create",
            "created",
            "creating",
            "grant",
            "granted",
            "granting",
            "enable",
            "enabled",
            "enabling",
            "activate",
            "activated",
            "allow",
            "allowed",
            "attach",
            "attached",
            "insert",
            "inserted",
            "restore",
            "restored",
        }
    ),
    "modify": frozenset(
        {
            "set",
            "update",
            "updated",
            "updating",
            "modify",
            "modified",
            "modifying",
            "patch",
            "patched",
            "alter",
            "altered",
            "change",
            "changed",
            "rename",
            "renamed",
            "replace",
            "replaced",
            "rotate",
            "rotated",
            "deploy",
            "deployed",
            "rollback",
            "restart",
            "restarted",
            "write",
            "wrote",
        }
    ),
}
_VERB_TO_CATEGORY = {
    verb: category for category, verbs in _CHANGE_VERB_WORDS.items() for verb in verbs
}
_CAMEL_BOUNDARY_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9]*")
_CHANGE_EVENT_KEYS = frozenset(
    {
        "change_id",
        "change_type",
        "change_summary",
        "window_start",
        "window_end",
        "maintenance_window",
    }
)
_CHANGE_RELATED_KEYS = frozenset({"changed", "outcome"})
_QUOTE_EXCLUDED_KEYS = frozenset(
    {
        "timestamp",
        "time",
        "ts",
        "severity",
        "level",
        "started_at",
        "finished_at",
        "start",
        "end",
        "run_id",
        "alert_id",
        "job_id",
        "change_id",
    }
)


def normalize_level(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = value.strip().upper().replace("-", "_")
    return _LEVEL_ALIASES.get(normalized)


def classify_status(value: Any) -> str:
    if not isinstance(value, str):
        return "unknown"
    normalized = re.sub(r"[\s-]+", "_", value.strip().lower())
    if not normalized:
        return "unknown"
    if normalized in _FAILURE_STATUSES:
        return "failure"
    if normalized in _SUCCESS_STATUSES:
        return "success"
    if normalized in _NEUTRAL_STATUSES:
        return "neutral"
    # Generic outcome prefixes/suffixes without incident vocabulary.
    if normalized.startswith("fail") or normalized.endswith("_failed") or normalized.endswith("_error"):
        return "failure"
    if normalized.startswith("success") or normalized.startswith("succeed"):
        return "success"
    return "unknown"


def line_level(line: str) -> str | None:
    """Return the strongest normalized log level token present in ``line``."""
    levels = {normalize_level(m) for m in _LEVEL_TOKEN_RE.findall(line)}
    levels.discard(None)
    for level in ("CRITICAL", "FATAL", "ERROR", "WARN", "INFO", "DEBUG", "TRACE"):
        if level in levels:
            return level
    return None


def _split_identifier_words(value: str) -> list[str]:
    out: list[str] = []
    for chunk in re.split(r"[^A-Za-z0-9]+", _CAMEL_BOUNDARY_RE.sub(" ", value)):
        chunk = chunk.strip().lower()
        if chunk and chunk not in out:
            out.append(chunk)
    return out


def classify_action_value(value: str | None) -> str | None:
    """Classify a structured action/method/change verb into a generic family."""
    if not isinstance(value, str) or not value.strip():
        return None
    for word in _split_identifier_words(value):
        category = _VERB_TO_CATEGORY.get(word)
        if category is not None:
            return category
    return None


def change_direction_annotation(value: str | None) -> str | None:
    """Return a plain-language annotation for a structured change direction."""
    category = classify_action_value(value)
    if category == "remove":
        return "disabled/revoked"
    if category == "add":
        return "added/enabled"
    if category == "modify":
        return "modified/updated"
    return None


def identifier_variants(value: str) -> set[str]:
    """Return lowercase identifier plus generic file/role-suffix stems."""
    low = value.strip().lower()
    variants = {low}
    for suffix in _IDENTIFIER_SUFFIXES:
        if low.endswith(suffix) and len(low) > len(suffix) + 2:
            variants.add(low[: -len(suffix)])
    return variants


def _iter_nested_items(obj: Any, depth: int = 0) -> Iterator[tuple[str, Any]]:
    if depth > 6:
        return
    if isinstance(obj, dict):
        for key, value in obj.items():
            yield str(key), value
            if isinstance(value, (dict, list)):
                yield from _iter_nested_items(value, depth + 1)
    elif isinstance(obj, list):
        for item in obj:
            if isinstance(item, (dict, list)):
                yield from _iter_nested_items(item, depth + 1)


def parse_json_records(content: str) -> list[dict[str, Any]]:
    """Return JSON object record(s) from evidence content, tolerating pretty/JSONL text."""
    text = content.strip()
    if not text:
        return []
    try:
        parsed = json.loads(text)
    except (ValueError, RecursionError):
        parsed = None
    if isinstance(parsed, dict):
        return [parsed]
    if isinstance(parsed, list):
        return [item for item in parsed if isinstance(item, dict)]
    records: list[dict[str, Any]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not (stripped.startswith("{") and stripped.endswith("}")):
            continue
        try:
            item = json.loads(stripped)
        except (ValueError, RecursionError):
            continue
        if isinstance(item, dict):
            records.append(item)
    return records


def json_field_values(ev: Any, names: frozenset[str] | tuple[str, ...]) -> list[str]:
    wanted = {n.lower() for n in names}
    out: list[str] = []
    for record in parse_json_records(str(getattr(ev, "content", ""))):
        for key, value in _iter_nested_items(record):
            if key.lower() in wanted and isinstance(value, (str, int, float)):
                text = str(value).strip()
                if text and text not in out:
                    out.append(text)
    return out


def evidence_levels(ev: Any) -> set[str]:
    levels: set[str] = set()
    meta = getattr(ev, "metadata", {}) or {}
    sev = normalize_level(meta.get("severity"))
    if sev:
        levels.add(sev)
    raw_levels = meta.get("levels")
    if isinstance(raw_levels, (list, tuple)):
        for raw in raw_levels:
            norm = normalize_level(raw)
            if norm:
                levels.add(norm)
    for value in json_field_values(ev, _SEVERITY_KEYS):
        norm = normalize_level(value)
        if norm:
            levels.add(norm)
    for match in _LEVEL_TOKEN_RE.findall(str(getattr(ev, "content", ""))):
        norm = normalize_level(match)
        if norm:
            levels.add(norm)
    return levels


def evidence_severity(ev: Any) -> str | None:
    levels = evidence_levels(ev)
    for level in ("CRITICAL", "FATAL", "ERROR", "WARN", "INFO", "DEBUG", "TRACE"):
        if level in levels:
            return level
    return None


def evidence_statuses(ev: Any) -> list[str]:
    meta = getattr(ev, "metadata", {}) or {}
    raw = [meta.get(key) for key in ("status", "state", "outcome", "result_status", "run_state")]
    raw.extend(json_field_values(ev, _STATUS_KEYS))
    return [str(item).strip() for item in raw if isinstance(item, (str, int, float)) and str(item).strip()]


def evidence_status_class(ev: Any) -> str:
    classes = {classify_status(status) for status in evidence_statuses(ev)}
    if "failure" in classes:
        return "failure"
    if "success" in classes:
        return "success"
    if "neutral" in classes:
        return "neutral"
    return "unknown"


def is_failure_evidence(ev: Any) -> bool:
    """True for structural failure signals: failure log level or failure status."""
    if getattr(ev, "kind", None) == "empty_result":
        return False
    if evidence_levels(ev) & _FAILURE_LEVELS:
        return True
    return evidence_status_class(ev) == "failure"


def is_anomaly_evidence(ev: Any) -> bool:
    """True for structural anomaly signals including WARN plus failure signals."""
    if getattr(ev, "kind", None) == "empty_result":
        return False
    if evidence_levels(ev) & _ANOMALY_LEVELS:
        return True
    return evidence_status_class(ev) == "failure"


def is_success_evidence(ev: Any) -> bool:
    return getattr(ev, "kind", None) != "empty_result" and evidence_status_class(ev) == "success"


def _has_any_key(ev: Any, keys: frozenset[str]) -> bool:
    meta = getattr(ev, "metadata", {}) or {}
    if any(str(k).lower() in keys for k in meta):
        return True
    for record in parse_json_records(str(getattr(ev, "content", ""))):
        for key, _ in _iter_nested_items(record):
            if key.lower() in keys:
                return True
    return False


def has_structured_keys(ev: Any, keys: frozenset[str]) -> bool:
    """True when metadata or any nested JSON key matches ``keys`` (case-insensitive)."""
    return _has_any_key(ev, keys)


def is_change_evidence(ev: Any) -> bool:
    """True for commits/config/data-contract records and structured action/audit records."""
    if getattr(ev, "kind", None) == "empty_result":
        return False
    if getattr(ev, "kind", None) in _CHANGE_KINDS:
        return True
    meta = getattr(ev, "metadata", {}) or {}
    action = meta.get("action")
    if isinstance(action, str) and action.strip():
        return True
    return _has_any_key(ev, _AUDIT_KEYS)


def is_audit_evidence(ev: Any) -> bool:
    if getattr(ev, "kind", None) != "empty_result" and _has_any_key(ev, _AUDIT_KEYS):
        return True
    meta = getattr(ev, "metadata", {}) or {}
    action = meta.get("action")
    return isinstance(action, str) and bool(action.strip())


def is_change_event_evidence(ev: Any) -> bool:
    """True for structured change/event records carrying change-id or window fields."""
    if getattr(ev, "kind", None) == "empty_result":
        return False
    return _has_any_key(ev, _CHANGE_EVENT_KEYS)


def is_change_related_evidence(ev: Any) -> bool:
    """Broader structural change/contract/outcome record check (no prose matching)."""
    if is_change_evidence(ev) or is_schema_evidence(ev):
        return True
    return _has_any_key(ev, _CHANGE_RELATED_KEYS)


def is_schema_evidence(ev: Any) -> bool:
    if getattr(ev, "kind", None) in ("csv_rows", "csv_chunk"):
        return True
    if getattr(ev, "kind", None) == "empty_result":
        return False
    meta = getattr(ev, "metadata", {}) or {}
    if isinstance(meta.get("header"), list):
        return True
    return _has_any_key(ev, _SCHEMA_KEYS)


def is_recovery_evidence(ev: Any) -> bool:
    """True for success status/outcome records or explicit healthy/success lines."""
    if getattr(ev, "kind", None) == "empty_result":
        return False
    if is_success_evidence(ev):
        return True
    if is_change_event_evidence(ev):
        return True
    for raw_line in str(getattr(ev, "content", "")).splitlines():
        line = raw_line.strip()
        if not line:
            continue
        for match in _STATUS_FIELD_RE.finditer(line):
            if classify_status(match.group(1)) == "success":
                return True
        if _HTTP_OK_RE.search(line):
            return True
        stripped = strip_log_prefix(line)
        if _SUCCESS_WORD_RE.search(stripped):
            # Require an explicit healthy/ok/completed word after log prefix rather
            # than arbitrary content substrings (e.g. "token" contains "ok").
            return True
    return False


def component_names(ev: Any) -> list[str]:
    meta = getattr(ev, "metadata", {}) or {}
    out: list[str] = []
    for key in ("component", "job", "job_name", "task", "table", "service", "dag_id"):
        val = meta.get(key)
        if isinstance(val, str) and val.strip() and val.strip() not in out:
            out.append(val.strip())
    for val in json_field_values(ev, _COMPONENT_KEYS):
        if val not in out:
            out.append(val)
    return out


def primary_component(ev: Any) -> str | None:
    names = component_names(ev)
    return names[0] if names else None


def _parse_dt(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None or dt.utcoffset() is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def structured_maintenance_windows(ev: Any) -> list[tuple[datetime, datetime]]:
    """Return declared maintenance windows from structured start/end JSON fields.

    Purely structural: recognizes common ``window_start``/``window_end`` (or
    ``maintenance_window`` start/end) fields on JSON records, validating order.
    """
    out: list[tuple[datetime, datetime]] = []
    for record in parse_json_records(str(getattr(ev, "content", ""))):
        flat: dict[str, Any] = {}
        for key, value in _iter_nested_items(record):
            low = key.lower()
            if low in ("window_start", "start", "window_end", "end"):
                flat.setdefault(low, value)
            elif low == "maintenance_window" and isinstance(value, dict):
                for sub_key, sub_value in value.items():
                    sub_low = str(sub_key).lower()
                    if sub_low in ("start", "start_time", "window_start"):
                        flat.setdefault("window_start", sub_value)
                    elif sub_low in ("end", "end_time", "window_end"):
                        flat.setdefault("window_end", sub_value)
        start = _parse_dt(flat.get("window_start"))
        end = _parse_dt(flat.get("window_end"))
        if start is not None and end is not None and start < end:
            out.append((start, end))
    return out


def structured_change_fields(ev: Any) -> list[str]:
    """Collect generic change/audit fields from metadata and JSON structure in stable order."""
    meta = getattr(ev, "metadata", {}) or {}
    records = parse_json_records(str(getattr(ev, "content", "")))
    flat: dict[str, list[str]] = {}
    for record in records:
        for key, value in _iter_nested_items(record):
            low = key.lower()
            if low in _CHANGE_FIELD_KEYS and isinstance(value, (str, int, float)):
                text = str(value).strip()
                if text:
                    flat.setdefault(low, []).append(text)
    # Also consider metadata action when content is text/free-form.
    for key in ("action", "methodName", "change_summary"):
        val = meta.get(key)
        if isinstance(val, str) and val.strip():
            flat.setdefault(key.lower(), []).append(val.strip())
    out: list[str] = []
    for key in _CHANGE_FIELD_KEYS:
        for text in flat.get(key, []):
            if key == "resourcename" and "/" in text:
                text = text.rsplit("/", 1)[-1]
            if text and text not in out:
                out.append(text)
    return out


def failure_message(ev: Any) -> str | None:
    """Extract the most informative structured message value without phrase matching."""
    candidates: list[tuple[int, str]] = []
    for record in parse_json_records(str(getattr(ev, "content", ""))):
        for key, value in _iter_nested_items(record):
            if not isinstance(value, str):
                continue
            low = key.lower()
            text = " ".join(value.split())
            if not text:
                continue
            for idx, preferred in enumerate(_MESSAGE_KEYS):
                if low == preferred or low.endswith(preferred):
                    candidates.append((idx, text))
                    break
    if not candidates:
        return None
    # Prefer the earliest recognized semantic field, then the most informative value.
    best_rank = min(rank for rank, _ in candidates)
    same_rank = [text for rank, text in candidates if rank == best_rank]
    same_rank.sort(key=lambda t: (-len(t), t))
    return same_rank[0]


def failure_message_from_text(text: str) -> str | None:
    """Extract a structured message field from JSON text, if any."""
    candidates: list[tuple[int, str]] = []
    for record in parse_json_records(text):
        for key, value in _iter_nested_items(record):
            if not isinstance(value, str):
                continue
            low = key.lower()
            cleaned = " ".join(value.split())
            if not cleaned:
                continue
            for idx, preferred in enumerate(_MESSAGE_KEYS):
                if low == preferred or low.endswith(preferred):
                    candidates.append((idx, cleaned))
                    break
    if not candidates:
        return None
    best_rank = min(rank for rank, _ in candidates)
    same_rank = [text for rank, text in candidates if rank == best_rank]
    same_rank.sort(key=lambda t: (-len(t), t))
    return same_rank[0]


def _failure_message_key_rank(ev: Any) -> int | None:
    """Return the strongest recognized structured message-field rank on ``ev``."""
    ranks: list[int] = []
    for record in parse_json_records(str(getattr(ev, "content", ""))):
        for key, value in _iter_nested_items(record):
            if not isinstance(value, str):
                continue
            low = key.lower()
            text = " ".join(value.split())
            if not text:
                continue
            for idx, preferred in enumerate(_MESSAGE_KEYS):
                if low == preferred or low.endswith(preferred):
                    ranks.append(idx)
                    break
    return min(ranks) if ranks else None


def failure_signal_rank(ev: Any) -> int:
    """Rank evidence by strength of structural failure signal (lower is stronger)."""
    if getattr(ev, "kind", None) == "empty_result":
        return 9
    key_rank = _failure_message_key_rank(ev)
    if key_rank is not None:
        # Alert/signal summaries describe the observed symptom; keep them below
        # detailed failure messages and actual error log lines.
        if _MESSAGE_KEYS[key_rank] == "summary":
            return 2
        return 0
    if evidence_levels(ev) & _FAILURE_LEVELS:
        return 1
    if evidence_status_class(ev) == "failure":
        return 2
    if "WARN" in evidence_levels(ev):
        return 3
    return 9


def failure_fragment(ev: Any, preferred_text: str | None = None) -> str:
    """Extract a concise observed-failure phrase using only structural signals.

    Prefers a structured message field, otherwise the strongest failure log line
    (latest among equal-severity lines). ``preferred_text`` is consulted for its
    own structured message or anomaly log line after structured evidence fields,
    so truncated JSON quote windows cannot hide the canonical message field.
    """
    def _lines_from_text(text: str) -> str | None:
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        scored: list[tuple[int, int, str]] = []
        for idx, line in enumerate(lines):
            level = line_level(line)
            if level in _FAILURE_LEVELS:
                scored.append((0, idx, strip_log_prefix(line)))
            elif level == "WARN":
                scored.append((1, idx, strip_log_prefix(line)))
        if scored:
            best = min(rank for rank, _, _ in scored)
            same = [item for item in scored if item[0] == best]
            # Latest line among the strongest severity class is the observed failure.
            return max(same, key=lambda item: item[1])[2]
        return None

    if preferred_text:
        msg = failure_message_from_text(preferred_text)
        if msg:
            return msg

    structured = failure_message(ev)
    if structured:
        return structured

    if preferred_text:
        frag = _lines_from_text(preferred_text)
        if frag:
            return frag

    content = str(getattr(ev, "content", ""))
    frag = _lines_from_text(content)
    if frag:
        return frag

    text = " ".join((preferred_text or content).split())
    if not text:
        return ""
    stripped = strip_log_prefix(text)
    return stripped or text


def missing_field_identifier(text: str) -> str | None:
    """Return a field/column identifier named by a generic missing-field phrase."""
    for pattern in _MISSING_FIELD_PATTERNS:
        match = pattern.search(text)
        if match:
            return match.group(1)
    return None


def schema_failure_present(ev: Any) -> bool:
    """True when evidence carries a structured schema or missing-field failure."""
    if getattr(ev, "kind", None) == "empty_result":
        return False
    if is_schema_evidence(ev) and getattr(ev, "kind", None) not in ("csv_rows", "csv_chunk"):
        return True
    text = failure_message(ev) or str(getattr(ev, "content", ""))
    return missing_field_identifier(text) is not None


def strip_log_prefix(line: str) -> str:
    """Remove leading excerpt/timestamp/log-level/component tokens from a log line."""
    original = " ".join(line.strip().split())
    text = _LEADING_EXCERPT_RE.sub("", original, count=1).strip()
    had_prefix = text != original
    after_ts = _LEADING_TS_RE.sub("", text, count=1).strip()
    if after_ts != text:
        had_prefix = True
        text = after_ts
    after_level = _LEADING_LEVEL_RE.sub("", text, count=1).strip()
    if after_level != text:
        had_prefix = True
        text = after_level
    if had_prefix:
        match = _LEADING_COMPONENT_RE.match(text)
        if match and not match.group(0).rstrip().endswith(":"):
            text = text[match.end():].strip()
    return text or original


def quote_interesting_keys() -> frozenset[str]:
    return _QUOTE_INTERESTING_KEYS


def quote_excluded_keys() -> frozenset[str]:
    return _QUOTE_EXCLUDED_KEYS


def quote_has_informative_content(text: str) -> bool:
    """True when text has non-metadata content suitable for an evidence quote."""
    records = parse_json_records(text)
    if not records:
        return True
    for record in records:
        for key, value in _iter_nested_items(record):
            low = key.lower()
            if low in _QUOTE_EXCLUDED_KEYS:
                continue
            if low in _QUOTE_INTERESTING_KEYS or low in _MESSAGE_FIELD_KEYS:
                return True
            if isinstance(value, str) and value.strip():
                return True
    return False


def quote_line_priority(line: str) -> int:
    low = line.strip().lower()
    if low.startswith(("-", "+")):
        return 0
    if _LEVEL_TOKEN_RE.search(line) and any(
        normalize_level(level) in _ANOMALY_LEVELS for level in _LEVEL_TOKEN_RE.findall(line)
    ):
        return 1
    if any(f'"{key}"' in low or f"{key}:" in low for key in _QUOTE_INTERESTING_KEYS):
        return 1
    return 2
