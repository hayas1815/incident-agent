"""Header-aware CSV adapter with row-group chunking."""

from __future__ import annotations

import csv
from typing import Any

from adapters.base import EvidenceDraft, extract_byte_offset, is_binary_text
from broker.sources import RetrievalResult

MAX_ROWS_PER_DRAFT = 25


class _LineBuffer:
    def __init__(self) -> None:
        self.parts: list[str] = []

    def write(self, text: str) -> int:
        self.parts.append(text)
        return len(text)

    def getvalue(self) -> str:
        return "".join(self.parts)


class CsvAdapter:
    """Parses comma-separated tables preserving headers in metadata."""

    name = "csv"

    def __init__(self, *, max_rows_per_draft: int = MAX_ROWS_PER_DRAFT) -> None:
        self._max_rows_per_draft = max_rows_per_draft

    def score(self, reference: str, text: str) -> float:
        if not text or is_binary_text(text):
            return 0.0
        lines = [line for line in text.splitlines()[:10] if line.strip()]
        if len(lines) < 2:
            return 0.0
        try:
            reader = csv.reader(lines)
            rows = list(reader)
        except (csv.Error, RecursionError):
            return 0.0
        if len(rows) < 2:
            return 0.0
        col_counts = [len(row) for row in rows]
        base = reference.lower().split("[")[0].strip()
        if col_counts[0] >= 2 and len(set(col_counts)) == 1:
            return 0.85 if base.endswith(".csv") else 0.65
        return 0.0

    def parse(self, result: RetrievalResult) -> list[EvidenceDraft]:
        raw_text = result.content
        if not raw_text.strip():
            return []

        offset = extract_byte_offset(result.reference)
        lines = raw_text.splitlines()
        dropped = 0
        if offset > 0 and lines:
            lines = lines[1:]
            dropped += 1
        if result.truncated and lines:
            lines = lines[:-1]
            dropped += 1

        try:
            rows = list(csv.reader(lines))
        except (csv.Error, RecursionError) as exc:
            return [
                EvidenceDraft(
                    source=result.source_name,
                    kind="text_chunk",
                    content=raw_text,
                    timestamp=None,
                    reference=result.reference,
                    metadata={"fallback_reason": f"csv_parse_error:{type(exc).__name__}"},
                )
            ]

        rows = [row for row in rows if row]
        if not rows:
            return []

        header = rows[0] if offset == 0 else []
        data_rows = rows[1:] if offset == 0 else rows
        if not data_rows:
            return []

        drafts: list[EvidenceDraft] = []
        for start_idx in range(0, len(data_rows), self._max_rows_per_draft):
            group = data_rows[start_idx : start_idx + self._max_rows_per_draft]
            row_start = start_idx + 1
            row_end = start_idx + len(group)
            buf = _LineBuffer()
            writer = csv.writer(buf, lineterminator="\n")
            if header:
                writer.writerow(header)
            writer.writerows(group)
            meta: dict[str, Any] = {"header": header, "row_count": len(group)}
            if dropped:
                meta["partial_records_dropped"] = dropped
            drafts.append(
                EvidenceDraft(
                    source=result.source_name,
                    kind="csv_rows",
                    content=buf.getvalue().rstrip("\n"),
                    timestamp=None,
                    reference=f"{result.reference} [rows {row_start}-{row_end}]",
                    metadata=meta,
                )
            )
        return drafts
