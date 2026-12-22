"""Fallback plain-text and binary-guard adapter."""

from __future__ import annotations

from adapters.base import (
    EvidenceDraft,
    format_chunk_ref,
    has_search_blocks,
    is_binary_text,
    split_search_blocks,
)
from broker.sources import RetrievalResult

MAX_CHUNK_LINES = 50
MAX_CHUNK_BYTES = 8_192


def chunk_lines(
    lines: list[str],
    *,
    max_lines: int = MAX_CHUNK_LINES,
    max_bytes: int = MAX_CHUNK_BYTES,
) -> list[tuple[int, int, str]]:
    """Split ``lines`` into contiguous chunks capped by line count and UTF-8 bytes."""
    chunks: list[tuple[int, int, str]] = []
    cur: list[str] = []
    cur_bytes = 0
    start_line = 1

    for idx, line in enumerate(lines, start=1):
        line_bytes = len((line + "\n").encode("utf-8"))
        if cur and (len(cur) >= max_lines or cur_bytes + line_bytes > max_bytes):
            chunks.append((start_line, idx - 1, "\n".join(cur)))
            cur = []
            cur_bytes = 0
            start_line = idx
        cur.append(line)
        cur_bytes += line_bytes

    if cur:
        chunks.append((start_line, len(lines), "\n".join(cur)))
    return chunks


class TextAdapter:
    """Always-positive fallback adapter; safely marks binary payloads."""

    name = "text"

    def score(self, reference: str, text: str) -> float:
        return 0.1

    def parse(self, result: RetrievalResult) -> list[EvidenceDraft]:
        text = result.content
        if is_binary_text(text):
            return [
                EvidenceDraft(
                    source=result.source_name,
                    kind="unparsed_binary",
                    content="Binary or non-text content could not be parsed as readable text.",
                    timestamp=None,
                    reference=result.reference,
                    metadata={"byte_length": len(text.encode("utf-8", errors="replace"))},
                )
            ]

        if has_search_blocks(text):
            drafts: list[EvidenceDraft] = []
            for block_ref, body in split_search_blocks(text):
                drafts.append(
                    EvidenceDraft(
                        source=result.source_name,
                        kind="search_excerpt",
                        content=body,
                        timestamp=None,
                        reference=block_ref,
                        metadata={},
                    )
                )
            return drafts

        lines = text.splitlines()
        if not lines:
            return []

        return [
            EvidenceDraft(
                source=result.source_name,
                kind="text_chunk",
                content=body,
                timestamp=None,
                reference=format_chunk_ref(result.reference, start, end),
                metadata={},
            )
            for start, end, body in chunk_lines(lines)
        ]
