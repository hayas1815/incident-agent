"""Pure, read-only adapter interfaces and deterministic registry."""

from __future__ import annotations

import re
from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

from agent.schemas import UtcDatetime
from broker.sources import RetrievalResult

_BYTE_OFFSET_RE = re.compile(r"\[bytes\s+(\d+)\.\.(\d+)\]")
_SEARCH_HEADER_RE = re.compile(r"^---\s+(.+?\s+\[lines\s+\d+-\d+\])\s+---$")


class EvidenceDraft(BaseModel):
    """Un-assigned evidence candidate emitted by a pure content adapter."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    source: str
    kind: str
    content: str
    timestamp: UtcDatetime | None = None
    reference: str
    metadata: dict[str, Any] = Field(default_factory=dict)


@runtime_checkable
class Adapter(Protocol):
    """Pure text-to-drafts adapter protocol (no I/O)."""

    name: str

    def score(self, reference: str, text: str) -> float:
        """Return a relevance score in ``[0.0, 1.0]`` for ``(reference, text)``."""
        ...

    def parse(self, result: RetrievalResult) -> list[EvidenceDraft]:
        """Convert a ``RetrievalResult`` into deterministic ``EvidenceDraft`` items."""
        ...


class AdapterRegistry:
    """Selects the highest-scoring adapter; ties break deterministically by name."""

    def __init__(self, adapters: list[Adapter]) -> None:
        if not adapters:
            raise ValueError("AdapterRegistry requires at least one adapter")
        self._adapters: tuple[Adapter, ...] = tuple(adapters)

    def select(self, reference: str, text: str) -> Adapter:
        """Return the winning adapter for ``(reference, text)``."""
        best_adapter: Adapter | None = None
        best_score = -1.0
        for adapter in self._adapters:
            raw_score = float(adapter.score(reference, text))
            score = max(0.0, min(1.0, raw_score))
            if score > best_score or (
                score == best_score
                and best_adapter is not None
                and adapter.name < best_adapter.name
            ):
                best_score = score
                best_adapter = adapter
        assert best_adapter is not None
        return best_adapter

    def parse_with_adapter(self, result: RetrievalResult) -> tuple[str, list[EvidenceDraft]]:
        """Dispatch ``result`` and return ``(adapter_name, drafts)``."""
        adapter = self.select(result.reference, result.content)
        try:
            return adapter.name, adapter.parse(result)
        except BaseException as exc:
            if not isinstance(exc, (Exception, RecursionError, MemoryError)):
                raise
            return adapter.name, [
                EvidenceDraft(
                    source=result.source_name,
                    kind="text_chunk",
                    content=result.content,
                    timestamp=None,
                    reference=result.reference,
                    metadata={
                        "fallback_reason": f"{adapter.name}_error:{type(exc).__name__}"
                    },
                )
            ]

    def parse(self, result: RetrievalResult) -> list[EvidenceDraft]:
        """Dispatch ``result`` to the highest-scoring adapter, failing safely to text."""
        _name, drafts = self.parse_with_adapter(result)
        return drafts


def extract_byte_offset(reference: str) -> int:
    """Return the starting byte offset from a broker reference, or ``0``."""
    match = _BYTE_OFFSET_RE.search(reference)
    return int(match.group(1)) if match else 0


def has_search_blocks(text: str) -> bool:
    """Return True if ``text`` uses ``FileReadOnlySource.search`` block headers."""
    return any(_SEARCH_HEADER_RE.match(line) for line in text.splitlines())


def split_search_blocks(text: str) -> list[tuple[str, str]]:
    """Parse ``--- <path> [lines A-B] ---`` blocks into ``(ref, body)`` pairs."""
    blocks: list[tuple[str, str]] = []
    cur_ref: str | None = None
    cur_lines: list[str] = []
    for line in text.splitlines():
        header = _SEARCH_HEADER_RE.match(line)
        if header:
            if cur_ref is not None:
                blocks.append((cur_ref, "\n".join(cur_lines)))
            cur_ref = header.group(1)
            cur_lines = []
        elif cur_ref is not None:
            cur_lines.append(line)
    if cur_ref is not None:
        blocks.append((cur_ref, "\n".join(cur_lines)))
    return blocks


def format_chunk_ref(base_ref: str, start_line: int, end_line: int) -> str:
    """Combine broker ``base_ref`` with a chunk's 1-based line range."""
    return f"{base_ref} [lines {start_line}-{end_line}]"


def is_binary_text(text: str) -> bool:
    """Return True if ``text`` looks like binary data rather than readable text."""
    if not text:
        return False
    if "\x00" in text:
        return True
    sample = text[:4096]
    control = sum(
        1
        for ch in sample
        if (ord(ch) < 32 and ch not in ("\n", "\r", "\t"))
        or ch == "\ufffd"
    )
    return (control / len(sample)) > 0.10
