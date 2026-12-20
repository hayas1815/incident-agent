"""Generic log adapter with chunking, timestamp extraction, and level detection."""

from __future__ import annotations

import re

from adapters.base import (
    EvidenceDraft,
    format_chunk_ref,
    has_search_blocks,
    is_binary_text,
    split_search_blocks,
)
from adapters.text_adapter import chunk_lines
from adapters.timestamps import parse_timestamp_in_line_detailed
from broker.sources import RetrievalResult

_LEVEL_RE = re.compile(r"\b(CRITICAL|FATAL|ERROR|WARN|WARNING|INFO|DEBUG|TRACE)\b")


class LogAdapter:
    """Chunks structured or unstructured log text into <=50 line / <=8 KiB drafts."""

    name = "log"

    def __init__(
        self,
        *,
        default_year: int = 2026,
        default_timezone: str | None = None,
    ) -> None:
        self._default_year = default_year
        self._default_timezone = default_timezone

    def score(self, reference: str, text: str) -> float:
        if not text or is_binary_text(text):
            return 0.0
        lines = [line for line in text.splitlines()[:50] if line.strip()]
        if not lines:
            return 0.0
        ts_hits = sum(
            1
            for line in lines
            if parse_timestamp_in_line_detailed(
                line,
                default_year=self._default_year,
                default_timezone=self._default_timezone,
            )
            is not None
        )
        level_hits = sum(1 for line in lines if _LEVEL_RE.search(line))
        score = 0.0
        if ts_hits:
            score += min(0.5, 0.25 + 0.1 * ts_hits)
        if level_hits:
            score += min(0.3, 0.1 + 0.05 * level_hits)
        if reference.lower().split("[")[0].strip().endswith(".log"):
            score += 0.2
        return min(1.0, score)

    def _build_draft(
        self,
        source: str,
        reference: str,
        body: str,
        kind: str,
    ) -> EvidenceDraft:
        first_ts = None
        last_ts = None
        tz_assumed: str | None = None
        tz_note: str | None = None
        tz_error: str | None = None
        levels: list[str] = []
        seen_levels: set[str] = set()

        for line in body.splitlines():
            parsed = parse_timestamp_in_line_detailed(
                line,
                default_year=self._default_year,
                default_timezone=self._default_timezone,
            )
            if parsed is not None:
                if first_ts is None:
                    first_ts = parsed.dt
                last_ts = parsed.dt
                if parsed.timezone_assumed is not None:
                    tz_assumed = parsed.timezone_assumed
                if parsed.timezone_note is not None:
                    tz_note = parsed.timezone_note
                if parsed.timezone_error is not None:
                    tz_error = parsed.timezone_error
            for lvl in _LEVEL_RE.findall(line):
                norm = "WARN" if lvl == "WARNING" else lvl
                if norm not in seen_levels:
                    seen_levels.add(norm)
                    levels.append(norm)

        metadata: dict[str, object] = {}
        if first_ts is not None:
            metadata["first_timestamp"] = first_ts.isoformat()
        if last_ts is not None:
            metadata["last_timestamp"] = last_ts.isoformat()
        if tz_assumed is not None:
            metadata["timezone_assumed"] = tz_assumed
        if tz_note is not None:
            metadata["timezone_note"] = tz_note
        if tz_error is not None:
            metadata["timezone_error"] = tz_error
        if levels:
            metadata["levels"] = levels

        return EvidenceDraft(
            source=source,
            kind=kind,
            content=body,
            timestamp=first_ts,
            reference=reference,
            metadata=metadata,
        )

    def parse(self, result: RetrievalResult) -> list[EvidenceDraft]:
        text = result.content
        if has_search_blocks(text):
            return [
                self._build_draft(result.source_name, block_ref, body, "log_search_excerpt")
                for block_ref, body in split_search_blocks(text)
            ]

        lines = text.splitlines()
        if not lines:
            return []

        return [
            self._build_draft(
                result.source_name,
                format_chunk_ref(result.reference, start, end),
                body,
                "log_chunk",
            )
            for start, end, body in chunk_lines(lines)
        ]
