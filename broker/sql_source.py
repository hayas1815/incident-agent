"""Read-only SQLite source for tests and offline incident bundles.

Note: ``validate_readonly_sql`` is defence in depth. Real deployments must also
use read-only database credentials and server-side access controls.
"""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

from broker.sql_guard import validate_readonly_sql
from broker.sources import (
    BlockedOperation,
    Clock,
    RetrievalResult,
    default_utc_clock,
)


class SqliteReadOnlySource:
    """Strictly read-only SQLite source using ``mode=ro`` URI and ``PRAGMA query_only=ON``."""

    def __init__(
        self,
        db_path: str | Path,
        *,
        name: str = "sqlite",
        max_rows: int = 200,
        max_bytes: int = 65_536,
        timeout_seconds: float = 2.0,
        clock: Clock | None = None,
    ) -> None:
        self._db_path = Path(db_path).resolve(strict=True)
        if not self._db_path.is_file():
            raise ValueError(f"db_path is not a file: {db_path}")
        self._name = name
        self._max_rows = max_rows
        self._max_bytes = max_bytes
        self._timeout_seconds = timeout_seconds
        self._clock: Clock = clock or default_utc_clock

    def _connect_ro(self) -> sqlite3.Connection:
        uri = f"{self._db_path.as_uri()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=self._timeout_seconds)
        conn.execute("PRAGMA query_only = ON")
        deadline = time.monotonic() + self._timeout_seconds

        def _progress() -> int:
            return 1 if time.monotonic() >= deadline else 0

        conn.set_progress_handler(_progress, 1000)
        return conn

    def _cap_content(self, text: str, truncated: bool) -> tuple[str, bool]:
        raw = text.encode("utf-8")
        if len(raw) > self._max_bytes:
            return raw[: self._max_bytes].decode("utf-8", errors="replace"), True
        return text, truncated

    def list(self, path: str = "") -> RetrievalResult:
        """List table and view names from ``sqlite_master``."""
        conn = self._connect_ro()
        try:
            cur = conn.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%' "
                "ORDER BY name"
            )
            names = [row[0] for row in cur.fetchmany(self._max_rows + 1)]
        finally:
            conn.close()

        truncated = len(names) > self._max_rows
        shown = names[: self._max_rows]
        content, truncated = self._cap_content("\n".join(shown), truncated)
        return RetrievalResult(
            source_name=self._name,
            reference=f"schema [tables 0..{len(shown)}]",
            content=content,
            truncated=truncated,
            retrieved_at=self._clock(),
        )

    def read(
        self,
        path: str,
        offset: int = 0,
        max_bytes: int | None = None,
    ) -> RetrievalResult:
        """Return DDL schema text for a named table or view."""
        if offset < 0:
            raise BlockedOperation("offset must be >= 0")
        limit = self._max_bytes if max_bytes is None else min(max_bytes, self._max_bytes)
        if limit < 0:
            raise BlockedOperation("max_bytes must be >= 0")

        conn = self._connect_ro()
        try:
            cur = conn.execute(
                "SELECT sql FROM sqlite_master "
                "WHERE type IN ('table', 'view') AND name = ?",
                (path,),
            )
            row = cur.fetchone()
        finally:
            conn.close()

        if row is None or row[0] is None:
            raise FileNotFoundError(f"Unknown table or view: {path}")

        raw = row[0].encode("utf-8")
        chunk = raw[offset : offset + limit + 1]
        truncated = len(chunk) > limit
        piece = chunk[:limit]
        end_byte = offset + len(piece)
        return RetrievalResult(
            source_name=self._name,
            reference=f"schema:{path} [bytes {offset}..{end_byte}]",
            content=piece.decode("utf-8", errors="replace"),
            truncated=truncated,
            retrieved_at=self._clock(),
        )

    def search(
        self,
        query: str | list[str],
        path: str = "",
    ) -> RetrievalResult:
        """Literal case-insensitive search over table names and DDL definitions."""
        terms = [query] if isinstance(query, str) else list(query)
        lower_terms = [t.lower() for t in terms if t]
        if not lower_terms:
            raise ValueError("search query must contain at least one non-empty term")

        conn = self._connect_ro()
        try:
            cur = conn.execute(
                "SELECT name, sql FROM sqlite_master "
                "WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%' "
                "ORDER BY name"
            )
            rows = cur.fetchall()
        finally:
            conn.close()

        hits: list[str] = []
        truncated = False
        for name, ddl in rows:
            haystack = f"{name}\n{ddl or ''}".lower()
            if any(term in haystack for term in lower_terms):
                if len(hits) >= self._max_rows:
                    truncated = True
                    break
                hits.append(f"{name}: {ddl or ''}")

        content, truncated = self._cap_content("\n".join(hits), truncated)
        return RetrievalResult(
            source_name=self._name,
            reference=f"schema [matches 0..{len(hits)}]",
            content=content,
            truncated=truncated,
            retrieved_at=self._clock(),
        )

    def query(self, sql: str) -> RetrievalResult:
        """Validate and execute a single read-only SQL query."""
        validated_sql = validate_readonly_sql(sql, dialect="sqlite")
        conn = self._connect_ro()
        try:
            cur = conn.execute(validated_sql)
            columns = [desc[0] for desc in (cur.description or [])]
            rows = cur.fetchmany(self._max_rows + 1)
        finally:
            conn.close()

        truncated = len(rows) > self._max_rows
        shown = rows[: self._max_rows]
        payload = [dict(zip(columns, row)) for row in shown]
        text = json.dumps(payload, indent=2, default=str)
        content, truncated = self._cap_content(text, truncated)
        return RetrievalResult(
            source_name=self._name,
            reference=f"query [rows 0..{len(shown)}]: {validated_sql[:120]}",
            content=content,
            truncated=truncated,
            retrieved_at=self._clock(),
        )
