"""Broad deterministic bundle intake via ReadOnlyBroker into EvidenceLedger."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from agent.bundle import Inventory, load_bundle, load_signals
from agent.bundle_guard import check_bundle_root, make_bundle_source
from agent.ledger import EvidenceLedger
from agent.schemas import InjectionFlag, Signal
from broker.broker import AuditEntry, ReadOnlyBroker
from broker.git_source import GitReadOnlySource
from broker.sources import BlockedOperation, BudgetExceeded, Clock, GitSourceError
from broker.sql_source import SqliteReadOnlySource
from safety.masker import MaskSession

DEFAULT_MAX_FILE_BYTES = 65_536
DEFAULT_MAX_TOTAL_BYTES = 1_048_576
DEFAULT_MAX_INTAKE_CALLS = 200
DEFAULT_GIT_LOG_LIMIT = 30
DEFAULT_MAX_SQLITE_DBS = 8
DEFAULT_MAX_SQLITE_TABLES = 24


class DeferredEntry(BaseModel):
    """File partially ingested or deferred due to intake byte caps."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    path: str
    size: int | None = None
    reason: str


class UnparsedEntry(BaseModel):
    """File discovered in inventory that was not ingested."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    path: str
    reason: str


class IntakeReport(BaseModel):
    """Deterministic summary of the intake phase and its separate broker budget."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    ingested_evidence_ids: tuple[str, ...] = ()
    deferred: tuple[DeferredEntry, ...] = ()
    unparsed: tuple[UnparsedEntry, ...] = ()
    git_repos: tuple[str, ...] = ()
    sqlite_sources: tuple[str, ...] = ()
    timezone_hint: str | None = None
    timezone_hint_applied: bool = False
    signals: tuple[Signal, ...] = ()
    signal_injection_flags: tuple[InjectionFlag, ...] = ()
    errors: tuple[str, ...] = ()
    total_bytes_ingested: int = Field(default=0, ge=0)
    budget_max_calls: int = Field(default=DEFAULT_MAX_INTAKE_CALLS, ge=0)
    budget_total_bytes: int = Field(default=DEFAULT_MAX_TOTAL_BYTES, ge=0)
    tool_call_count: int = Field(default=0, ge=0)
    blocked_count: int = Field(default=0, ge=0)
    error_count: int = Field(default=0, ge=0)
    audit_log: tuple[AuditEntry, ...] = ()


def run_intake(
    bundle_root: str | Path,
    mask_session: MaskSession,
    *,
    repo_root: str | Path | None = None,
    clock: Clock | None = None,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
    max_total_bytes: int = DEFAULT_MAX_TOTAL_BYTES,
    max_calls: int = DEFAULT_MAX_INTAKE_CALLS,
    git_log_limit: int = DEFAULT_GIT_LOG_LIMIT,
    max_sqlite_dbs: int = DEFAULT_MAX_SQLITE_DBS,
    max_sqlite_tables: int = DEFAULT_MAX_SQLITE_TABLES,
    use_manifest_timezone: bool = True,
) -> tuple[EvidenceLedger, IntakeReport]:
    """Run inventory + broad intake using its own ``ReadOnlyBroker`` instance."""
    resolved_bundle = Path(bundle_root).resolve(strict=True)
    if repo_root is not None:
        check_bundle_root(resolved_bundle, repo_root)

    file_src = make_bundle_source(
        resolved_bundle,
        name="files",
        max_bytes=max_file_bytes,
        clock=clock,
    )
    inv_broker = ReadOnlyBroker(
        {"files": file_src},
        mask_session,
        max_calls=max_calls,
        max_bytes_per_call=max_file_bytes,
        clock=clock,
    )
    inv: Inventory = load_bundle(
        str(resolved_bundle),
        inv_broker,
        source="files",
        repo_root=str(repo_root) if repo_root is not None else None,
        max_sniff_bytes=min(8_192, max_file_bytes),
        max_file_bytes=max_file_bytes,
    )

    sig_res = load_signals(
        str(resolved_bundle),
        inv_broker,
        mask_session,
        source="files",
        repo_root=str(repo_root) if repo_root is not None else None,
    )

    tz_hint = inv.timezone_hint
    apply_tz = bool(use_manifest_timezone and tz_hint)
    ledger = EvidenceLedger(
        mask_session,
        clock=clock,
        default_timezone=tz_hint if apply_tz else None,
    )

    ingested_ids: list[str] = []
    deferred: list[DeferredEntry] = []
    unparsed: list[UnparsedEntry] = []
    errors: list[str] = list(inv.errors) + list(sig_res.errors)
    total_bytes = 0

    parsed_entries = []
    for entry in inv.entries:
        if entry.parsed:
            parsed_entries.append(entry)
        elif entry.adapter == "sqlite":
            # Ingested below through the read-only SQLITE broker source/schema
            # path; do not report it as an unparsed file unless SQL ingestion fails.
            continue
        else:
            unparsed.append(
                UnparsedEntry(path=entry.path, reason=entry.reason or "not parsed")
            )

    # Deterministic breadth-first order: smallest known size first, then path.
    parsed_entries.sort(
        key=lambda e: (e.size if e.size is not None else 10**12, e.path)
    )

    for entry in parsed_entries:
        remaining = max_total_bytes - total_bytes
        if remaining <= 0:
            deferred.append(
                DeferredEntry(
                    path=entry.path,
                    size=entry.size,
                    reason="deferred: total intake cap reached",
                )
            )
            continue

        read_limit = min(max_file_bytes, remaining)
        try:
            res = inv_broker.call(
                "read",
                "files",
                path=entry.path,
                offset=0,
                max_bytes=read_limit,
            )
        except (BlockedOperation, BudgetExceeded, OSError, FileNotFoundError) as exc:
            errors.append(f"intake read failed for {entry.path}: {exc}")
            deferred.append(
                DeferredEntry(
                    path=entry.path,
                    size=entry.size,
                    reason=f"deferred: {type(exc).__name__}",
                )
            )
            continue

        byte_len = len(res.content.encode("utf-8"))
        total_bytes += byte_len
        extra_meta = {"truncated_file": True} if res.truncated else None
        stored = ledger.ingest(res, extra_metadata=extra_meta)
        for ev in stored:
            if ev.id not in ingested_ids:
                ingested_ids.append(ev.id)
        if res.truncated:
            deferred.append(
                DeferredEntry(
                    path=entry.path,
                    size=entry.size,
                    reason="partially read: use search",
                )
            )

    # Bounded git history through GitReadOnlySource (counts toward total_bytes).
    git_audit: list[AuditEntry] = []
    git_calls = 0
    git_blocked = 0
    git_errors = 0
    for idx, repo_rel in enumerate(sorted(inv.git_repos)):
        remaining = max_total_bytes - total_bytes
        if remaining <= 0:
            deferred.append(
                DeferredEntry(
                    path=f"{repo_rel}/.git",
                    size=None,
                    reason="deferred: total intake cap reached",
                )
            )
            continue
        repo_path = resolved_bundle if repo_rel == "." else resolved_bundle / repo_rel
        src_name = "git" if idx == 0 else f"git_{idx}"
        git_cap = min(max_file_bytes, remaining)
        try:
            git_src = GitReadOnlySource(
                repo_path,
                root=resolved_bundle,
                name=src_name,
                max_bytes=git_cap,
                clock=clock,
            )
            git_broker = ReadOnlyBroker(
                {src_name: git_src},
                mask_session,
                max_calls=max_calls,
                max_bytes_per_call=git_cap,
                clock=clock,
            )
            res = git_broker.call(
                "list", src_name, op="log", flags=["-p"], limit=git_log_limit
            )
            git_audit.extend(git_broker.audit_log())
            git_calls += git_broker.tool_call_count
            git_blocked += git_broker.blocked_count
            git_errors += git_broker.error_count
        except (BlockedOperation, BudgetExceeded, GitSourceError) as exc:
            errors.append(f"git intake failed for {repo_rel}: {exc}")
            continue

        total_bytes += len(res.content.encode("utf-8"))
        extra_meta = {"truncated_file": True} if res.truncated else None
        stored = ledger.ingest(res, extra_metadata=extra_meta)
        for ev in stored:
            if ev.id not in ingested_ids:
                ingested_ids.append(ev.id)
        if res.truncated:
            deferred.append(
                DeferredEntry(
                    path=f"{repo_rel}/.git",
                    size=None,
                    reason="partially read: use search",
                )
            )

    # Bounded SQLite schema metadata through strictly read-only SqliteReadOnlySource.
    sqlite_audit: list[AuditEntry] = []
    sqlite_calls = 0
    sqlite_blocked = 0
    sqlite_errors = 0
    sqlite_sources: list[str] = []
    sqlite_paths = sorted(
        entry.path for entry in inv.entries if entry.adapter == "sqlite"
    )
    table_limit = max(0, max_sqlite_tables)
    for idx, db_rel in enumerate(sqlite_paths):
        if idx >= max(0, max_sqlite_dbs):
            deferred.append(
                DeferredEntry(
                    path=db_rel,
                    size=None,
                    reason="deferred: sqlite source cap reached",
                )
            )
            continue
        try:
            db_path = (resolved_bundle / db_rel).resolve(strict=True)
        except OSError as exc:
            errors.append(f"sqlite intake failed for {db_rel}: {exc}")
            unparsed.append(
                UnparsedEntry(
                    path=db_rel,
                    reason=f"sqlite database unavailable: {type(exc).__name__}",
                )
            )
            continue
        if not db_path.is_relative_to(resolved_bundle) or not db_path.is_file():
            errors.append(f"sqlite intake rejected for {db_rel}: path outside bundle root")
            unparsed.append(
                UnparsedEntry(
                    path=db_rel,
                    reason="sqlite database path escapes bundle root",
                )
            )
            continue
        remaining = max_total_bytes - total_bytes
        if remaining <= 0:
            deferred.append(
                DeferredEntry(
                    path=db_rel,
                    size=None,
                    reason="deferred: total intake cap reached",
                )
            )
            continue

        src_name = "sqlite" if idx == 0 else f"sqlite_{idx}"
        db_cap = min(max_file_bytes, remaining)
        sql_broker: ReadOnlyBroker | None = None
        list_ok = False
        try:
            sql_src = SqliteReadOnlySource(
                db_path,
                name=src_name,
                max_rows=min(200, max(1, table_limit)),
                max_bytes=db_cap,
                clock=clock,
            )
            sql_broker = ReadOnlyBroker(
                {src_name: sql_src},
                mask_session,
                max_calls=max_calls,
                max_bytes_per_call=db_cap,
                clock=clock,
            )
            list_res = sql_broker.call("list", src_name)
            list_ok = True
            total_bytes += len(list_res.content.encode("utf-8"))
            stored = ledger.ingest(
                list_res, extra_metadata={"sqlite_source": db_rel}
            )
            for ev in stored:
                if ev.id not in ingested_ids:
                    ingested_ids.append(ev.id)

            tables = [
                line.strip()
                for line in list_res.content.splitlines()
                if line.strip()
            ]
            if len(tables) > table_limit or list_res.truncated:
                deferred.append(
                    DeferredEntry(
                        path=db_rel,
                        size=None,
                        reason="deferred: sqlite table cap reached",
                    )
                )
                tables = tables[:table_limit]

            for table in tables:
                remaining = max_total_bytes - total_bytes
                if remaining <= 0:
                    deferred.append(
                        DeferredEntry(
                            path=db_rel,
                            size=None,
                            reason="deferred: total intake cap reached",
                        )
                    )
                    break
                table_res = sql_broker.call(
                    "read",
                    src_name,
                    path=table,
                    max_bytes=min(db_cap, remaining),
                )
                total_bytes += len(table_res.content.encode("utf-8"))
                table_stored = ledger.ingest(
                    table_res, extra_metadata={"sqlite_source": db_rel}
                )
                for ev in table_stored:
                    if ev.id not in ingested_ids:
                        ingested_ids.append(ev.id)
                if table_res.truncated:
                    deferred.append(
                        DeferredEntry(
                            path=db_rel,
                            size=None,
                            reason=f"sqlite schema truncated for table {table}",
                        )
                    )
        except (
            BlockedOperation,
            BudgetExceeded,
            OSError,
            ValueError,
            sqlite3.Error,
        ) as exc:
            errors.append(f"sqlite intake failed for {db_rel}: {exc}")
            if not list_ok:
                unparsed.append(
                    UnparsedEntry(
                        path=db_rel,
                        reason=f"sqlite database intake failed: {type(exc).__name__}",
                    )
                )
        finally:
            if sql_broker is not None:
                sqlite_audit.extend(sql_broker.audit_log())
                sqlite_calls += sql_broker.tool_call_count
                sqlite_blocked += sql_broker.blocked_count
                sqlite_errors += sql_broker.error_count
        if list_ok:
            sqlite_sources.append(db_rel)

    all_audit = tuple(inv_broker.audit_log()) + tuple(git_audit) + tuple(sqlite_audit)
    report = IntakeReport(
        ingested_evidence_ids=tuple(ingested_ids),
        deferred=tuple(deferred),
        unparsed=tuple(unparsed),
        git_repos=tuple(sorted(inv.git_repos)),
        sqlite_sources=tuple(sqlite_sources),
        timezone_hint=tz_hint,
        timezone_hint_applied=apply_tz,
        signals=sig_res.signals,
        signal_injection_flags=sig_res.injection_flags,
        errors=tuple(errors),
        total_bytes_ingested=total_bytes,
        budget_max_calls=max_calls,
        budget_total_bytes=max_total_bytes,
        tool_call_count=inv_broker.tool_call_count + git_calls + sqlite_calls,
        blocked_count=inv_broker.blocked_count + git_blocked + sqlite_blocked,
        error_count=inv_broker.error_count + git_errors + sqlite_errors,
        audit_log=all_audit,
    )
    return ledger, report
