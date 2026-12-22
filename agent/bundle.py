"""Broker-only bundle inventory and tolerant signal loader.

This module uses ONLY ``ReadOnlyBroker`` calls. It never imports ``os``,
``pathlib``, ``io``, ``subprocess``, or ``socket`` and never calls ``open()``.
"""

from __future__ import annotations

import json
import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from adapters import AdapterRegistry, default_registry
from adapters.base import is_binary_text
from adapters.timestamps import parse_timestamp_value
from agent.bundle_guard import check_bundle_root
from agent.schemas import InjectionFlag, Signal
from broker.broker import AuditEntry, ReadOnlyBroker
from broker.sources import BlockedOperation, BudgetExceeded
from safety.masker import MaskSession
from safety.pipeline import sanitize_signal

_ESCAPING_SYMLINK_SUFFIX = " [escaping symlink: not followed]"

_SQLITE_EXTENSIONS = frozenset({".sqlite", ".sqlite3", ".db"})
_UNSUPPORTED_EXTENSIONS = frozenset(
    {
        ".xlsx",
        ".xls",
        ".pdf",
        ".zip",
        ".gz",
        ".tar",
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".bin",
        ".parquet",
    }
)

_TZ_OFFSET_RE = re.compile(r"^[+-](?:[01]\d|2[0-3]):[0-5]\d$")
_TZ_IANA_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_+-]*(?:/[A-Za-z0-9_+-]+){0,2}$")

DEFAULT_SNIFF_BYTES = 8_192
DEFAULT_MAX_ENTRIES = 5_000
DEFAULT_MAX_DEPTH = 16


class InventoryEntry(BaseModel):
    """Inventory record for a single discovered bundle path (NOT evidence).

    ``parsed=True`` means an adapter will be used when reading the file, not
    that the file's contents are guaranteed to be valid.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    path: str
    size: int | None = None
    adapter: str | None = None
    parsed: bool
    reason: str | None = None


class Inventory(BaseModel):
    """Read-only bundle inventory plus separate broker audit/usage metadata."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    entries: tuple[InventoryEntry, ...] = ()
    git_repos: tuple[str, ...] = ()
    timezone_hint: str | None = None
    errors: tuple[str, ...] = ()
    audit_log: tuple[AuditEntry, ...] = ()
    tool_call_count: int = Field(default=0, ge=0)
    blocked_count: int = Field(default=0, ge=0)
    error_count: int = Field(default=0, ge=0)


class SignalLoadResult(BaseModel):
    """Sanitized signals loaded from ``signal.json`` or ``alerts/*.json``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    signals: tuple[Signal, ...] = ()
    injection_flags: tuple[InjectionFlag, ...] = ()
    masked_count: int = Field(default=0, ge=0)
    errors: tuple[str, ...] = ()


def _extension_of(path: str) -> str:
    name = path.rsplit("/", 1)[-1]
    if "." not in name:
        return ""
    return "." + name.rsplit(".", 1)[-1].lower()


def _validate_timezone_hint(value: Any) -> tuple[str | None, str | None]:
    if value is None:
        return None, None
    if not isinstance(value, str):
        return None, f"Invalid manifest timezone type: {type(value).__name__}"
    candidate = value.strip()
    if not candidate:
        return None, "Manifest timezone must not be empty"
    if candidate == "UTC" or _TZ_OFFSET_RE.match(candidate) or _TZ_IANA_RE.match(candidate):
        return candidate, None
    return None, f"Invalid manifest timezone value: {candidate[:60]!r}"


def _join_rel(prefix: str, name: str) -> str:
    return f"{prefix}/{name}" if prefix else name


def load_bundle(
    root: str,
    broker: ReadOnlyBroker,
    *,
    source: str = "files",
    repo_root: str | None = None,
    registry: AdapterRegistry | None = None,
    max_sniff_bytes: int = DEFAULT_SNIFF_BYTES,
    max_file_bytes: int | None = None,
    max_entries: int = DEFAULT_MAX_ENTRIES,
    max_depth: int = DEFAULT_MAX_DEPTH,
) -> Inventory:
    """Build a read-only ``Inventory`` strictly via ``broker`` list/read calls.

    The inventory is NOT evidence and creates zero ledger entries.
    """
    if repo_root is not None:
        check_bundle_root(root, repo_root)

    reg = registry or default_registry()
    entries: list[InventoryEntry] = []
    git_repos: list[str] = []
    errors: list[str] = []
    timezone_hint: str | None = None
    visited_dirs: set[str] = set()
    limit_hit = False

    def _walk(rel_dir: str, depth: int) -> None:
        nonlocal limit_hit, timezone_hint
        if limit_hit:
            return
        if depth > max_depth:
            errors.append(f"max_depth ({max_depth}) exceeded at {rel_dir or '.'}")
            return
        if rel_dir in visited_dirs:
            errors.append(f"directory loop skipped at {rel_dir}")
            return
        visited_dirs.add(rel_dir)

        try:
            res = broker.call("list", source, path=rel_dir)
        except (BlockedOperation, BudgetExceeded, OSError, FileNotFoundError) as exc:
            errors.append(f"list failed for {rel_dir or '.'}: {exc}")
            return

        if res.truncated:
            errors.append(f"directory listing truncated at {rel_dir or '.'}")

        for raw_name in res.content.splitlines():
            if len(entries) >= max_entries:
                errors.append(f"max_entries ({max_entries}) reached")
                limit_hit = True
                return
            name = raw_name.strip()
            if not name:
                continue

            if name.endswith(_ESCAPING_SYMLINK_SUFFIX):
                link_name = name[: -len(_ESCAPING_SYMLINK_SUFFIX)]
                rel_path = _join_rel(rel_dir, link_name)
                entries.append(
                    InventoryEntry(
                        path=rel_path,
                        size=None,
                        adapter=None,
                        parsed=False,
                        reason="escaping symlink: not followed",
                    )
                )
                continue

            if name.endswith("/"):
                dir_name = name[:-1]
                child_rel = _join_rel(rel_dir, dir_name)
                if dir_name == ".git":
                    git_repos.append(rel_dir or ".")
                    entries.append(
                        InventoryEntry(
                            path=child_rel,
                            size=None,
                            adapter="git",
                            parsed=False,
                            reason="git repository (use git source)",
                        )
                    )
                    continue
                _walk(child_rel, depth + 1)
                continue

            rel_path = _join_rel(rel_dir, name)
            ext = _extension_of(rel_path)

            if ext in _SQLITE_EXTENSIONS:
                entries.append(
                    InventoryEntry(
                        path=rel_path,
                        size=None,
                        adapter="sqlite",
                        parsed=False,
                        reason="sqlite database: query via SQL source",
                    )
                )
                continue

            if ext in _UNSUPPORTED_EXTENSIONS:
                entries.append(
                    InventoryEntry(
                        path=rel_path,
                        size=None,
                        adapter=None,
                        parsed=False,
                        reason=f"unsupported format: {ext.lstrip('.')}",
                    )
                )
                continue

            try:
                sample_res = broker.call(
                    "read",
                    source,
                    path=rel_path,
                    offset=0,
                    max_bytes=max_sniff_bytes,
                )
            except (BlockedOperation, BudgetExceeded, OSError, FileNotFoundError) as exc:
                entries.append(
                    InventoryEntry(
                        path=rel_path,
                        size=None,
                        adapter=None,
                        parsed=False,
                        reason=f"read failed: {type(exc).__name__}",
                    )
                )
                errors.append(f"read failed for {rel_path}: {exc}")
                continue

            sample_bytes = len(sample_res.content.encode("utf-8"))
            size: int | None = None if sample_res.truncated else sample_bytes

            if rel_path == "manifest.json":
                try:
                    raw_manifest = json.loads(sample_res.content)
                except ValueError as exc:
                    errors.append(f"malformed manifest.json: {exc}")
                else:
                    if isinstance(raw_manifest, dict) and "timezone" in raw_manifest:
                        tz_val, tz_err = _validate_timezone_hint(raw_manifest["timezone"])
                        if tz_err:
                            errors.append(tz_err)
                        else:
                            timezone_hint = tz_val
                    elif not isinstance(raw_manifest, dict):
                        errors.append("manifest.json root must be a JSON object")

            if max_file_bytes is not None and sample_bytes > max_file_bytes:
                entries.append(
                    InventoryEntry(
                        path=rel_path,
                        size=size,
                        adapter=None,
                        parsed=False,
                        reason="exceeds size limit",
                    )
                )
                continue

            if is_binary_text(sample_res.content):
                entries.append(
                    InventoryEntry(
                        path=rel_path,
                        size=size,
                        adapter=None,
                        parsed=False,
                        reason="binary file",
                    )
                )
                continue

            guessed = reg.select(rel_path, sample_res.content).name
            entries.append(
                InventoryEntry(
                    path=rel_path,
                    size=size,
                    adapter=guessed,
                    parsed=True,
                    reason=None,
                )
            )

    _walk("", 0)
    return Inventory(
        entries=tuple(entries),
        git_repos=tuple(git_repos),
        timezone_hint=timezone_hint,
        errors=tuple(errors),
        audit_log=broker.audit_log(),
        tool_call_count=broker.tool_call_count,
        blocked_count=broker.blocked_count,
        error_count=broker.error_count,
    )


def _first_str(data: dict[str, Any], keys: tuple[str, ...]) -> str | None:
    for key in keys:
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _normalize_signal_dict(
    data: dict[str, Any],
    default_id: str,
    default_source: str,
) -> Signal:
    source_id = _first_str(data, ("id", "alert_id", "name"))
    sig_source = _first_str(data, ("source", "system")) or default_source
    summary = _first_str(data, ("summary", "message", "description", "title"))
    if summary is None:
        summary = json.dumps(data, sort_keys=True, ensure_ascii=False)[:500]
    raw_kind = _first_str(data, ("kind", "type"))
    if raw_kind is not None and raw_kind.lower() in {"alert", "ticket", "unparsed_signal"}:
        kind = raw_kind.lower()
    else:
        kind = "alert"

    ts = None
    for key in ("timestamp", "time", "fired_at", "created_at"):
        if key in data:
            parsed = parse_timestamp_value(data[key])
            if parsed is not None:
                ts = parsed[0]
                break

    meta: dict[str, Any] = {"original": data}
    if source_id is not None:
        meta["source_id"] = source_id
    sev = _first_str(data, ("severity", "level"))
    if sev is not None:
        meta["severity"] = sev

    return Signal(
        id=default_id,
        source=sig_source,
        kind=kind,
        summary=summary,
        timestamp=ts,
        metadata=meta,
    )


def load_signals(
    root: str,
    broker: ReadOnlyBroker,
    session: MaskSession,
    *,
    source: str = "files",
    repo_root: str | None = None,
) -> SignalLoadResult:
    """Load and sanitize signals from ``signal.json`` and/or ``alerts/*.json``."""
    if repo_root is not None:
        check_bundle_root(root, repo_root)

    signal_paths: list[str] = []
    errors: list[str] = []

    try:
        top = broker.call("list", source, path="")
        top_names = {line.strip() for line in top.content.splitlines() if line.strip()}
    except (BlockedOperation, BudgetExceeded, OSError, FileNotFoundError) as exc:
        return SignalLoadResult(errors=(f"Unable to list bundle root: {exc}",))

    if "signal.json" in top_names:
        signal_paths.append("signal.json")
    for plain_name in ("ticket.md", "signal.txt"):
        if plain_name in top_names:
            signal_paths.append(plain_name)

    if "alerts/" in top_names:
        try:
            alert_list = broker.call("list", source, path="alerts")
            for name in sorted(alert_list.content.splitlines()):
                clean = name.strip()
                if clean.endswith(".json") and not clean.endswith("/"):
                    signal_paths.append(f"alerts/{clean}")
        except (BlockedOperation, BudgetExceeded, OSError, FileNotFoundError) as exc:
            errors.append(f"Unable to list alerts/: {exc}")

    if not signal_paths:
        errors.append("No signal file found (expected signal.json, ticket.md, signal.txt, or alerts/*.json)")
        return SignalLoadResult(errors=tuple(errors))

    signals: list[Signal] = []
    all_flags: list[InjectionFlag] = []
    total_masked = 0
    seq = 0

    for rel_path in sorted(signal_paths):
        try:
            res = broker.call("read", source, path=rel_path)
        except (BlockedOperation, BudgetExceeded, OSError, FileNotFoundError) as exc:
            errors.append(f"Failed to read {rel_path}: {exc}")
            continue

        raw_text = res.content.strip()
        if not raw_text:
            errors.append(f"Empty signal file: {rel_path}")
            continue

        if rel_path.endswith((".md", ".txt")):
            seq += 1
            ticket_sig = Signal(
                id=f"S-{seq:03d}",
                source=rel_path,
                kind="ticket",
                summary=raw_text[:500],
                timestamp=None,
                metadata={"raw_text": raw_text[:2000]},
            )
            sanitized, flags, m_count = sanitize_signal(ticket_sig, session)
            signals.append(sanitized)
            all_flags.extend(flags)
            total_masked += m_count
            continue

        try:
            payload = json.loads(raw_text)
        except ValueError as exc:
            errors.append(f"Malformed signal JSON in {rel_path}: {exc}")
            seq += 1
            raw_sig = Signal(
                id=f"S-{seq:03d}",
                source=rel_path,
                kind="unparsed_signal",
                summary=raw_text[:500],
                timestamp=None,
                metadata={"raw_text": raw_text[:2000], "parse_error": str(exc)},
            )
            sanitized, flags, m_count = sanitize_signal(raw_sig, session)
            signals.append(sanitized)
            all_flags.extend(flags)
            total_masked += m_count
            continue

        items = payload if isinstance(payload, list) else [payload]
        for item in items:
            seq += 1
            default_id = f"S-{seq:03d}"
            if isinstance(item, dict):
                sig = _normalize_signal_dict(item, default_id, rel_path)
            else:
                sig = Signal(
                    id=default_id,
                    source=rel_path,
                    kind="alert",
                    summary=str(item)[:500],
                    timestamp=None,
                    metadata={"original": item},
                )
            sanitized, flags, m_count = sanitize_signal(sig, session)
            signals.append(sanitized)
            all_flags.extend(flags)
            total_masked += m_count

    return SignalLoadResult(
        signals=tuple(signals),
        injection_flags=tuple(all_flags),
        masked_count=total_masked,
        errors=tuple(errors),
    )
