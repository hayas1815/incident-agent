"""Read-only broker interfaces, result model, and exception types."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

from agent.schemas import UtcDatetime

Clock = Callable[[], datetime]


def default_utc_clock() -> datetime:
    """Return the current timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


class BlockedOperation(Exception):
    """Raised when a verb, source, argument, path, or SQL query is disallowed."""


class BudgetExceeded(Exception):
    """Raised when a broker call or byte budget limit is exceeded."""


class RetrievalResult(BaseModel):
    """Raw, un-sanitized read result returned by a read-only source."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    source_name: str
    reference: str
    content: str
    truncated: bool
    retrieved_at: UtcDatetime = Field(default_factory=default_utc_clock)


@runtime_checkable
class ReadOnlySource(Protocol):
    """Read-only source interface. No write, delete, move, or exec methods."""

    def list(self, path: str = "") -> RetrievalResult:
        """List entries available at ``path``."""
        ...

    def read(
        self,
        path: str,
        offset: int = 0,
        max_bytes: int | None = None,
    ) -> RetrievalResult:
        """Read bytes starting at ``offset`` from ``path``."""
        ...

    def search(
        self,
        query: str | list[str],
        path: str = "",
    ) -> RetrievalResult:
        """Search literally (case-insensitive) within ``path``."""
        ...


@runtime_checkable
class SqlReadOnlySource(ReadOnlySource, Protocol):
    """Read-only SQL source interface extending ``ReadOnlySource`` with ``query``."""

    def query(self, sql: str) -> RetrievalResult:
        """Execute a validated read-only SQL query."""
        ...
