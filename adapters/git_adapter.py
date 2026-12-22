"""Git commit log/show adapter emitting one EvidenceDraft per commit."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

from adapters.base import EvidenceDraft, is_binary_text
from broker.sources import RetrievalResult

_FULL_COMMIT_RE = re.compile(r"^commit\s+([0-9a-f]{7,40})\b", re.MULTILINE)
_AUTHOR_RE = re.compile(r"^Author:\s*(.+)$", re.MULTILINE)
_DATE_RE = re.compile(r"^Date:\s*(.+)$", re.MULTILINE)
_ONELINE_RE = re.compile(r"^([0-9a-f]{7,40})\s+(.+)$")


def _parse_git_date(raw: str) -> tuple[datetime, bool] | None:
    try:
        dt = parsedate_to_datetime(raw.strip())
    except (TypeError, ValueError):
        dt = None
    if dt is not None:
        if dt.tzinfo is None or dt.utcoffset() is None:
            return dt.replace(tzinfo=timezone.utc), True
        return dt.astimezone(timezone.utc), False
    try:
        norm = raw.strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(norm)
        if dt.tzinfo is None or dt.utcoffset() is None:
            return dt.replace(tzinfo=timezone.utc), True
        return dt.astimezone(timezone.utc), False
    except ValueError:
        return None


class GitAdapter:
    """Parses ``git log`` and ``git show`` output into one draft per commit."""

    name = "git"

    def score(self, reference: str, text: str) -> float:
        if not text or is_binary_text(text):
            return 0.0
        if reference.startswith(("git log", "git show")):
            return 0.95
        if _FULL_COMMIT_RE.search(text) and ("Author:" in text or "Date:" in text):
            return 0.9
        return 0.0

    def parse(self, result: RetrievalResult) -> list[EvidenceDraft]:
        text = result.content.strip()
        if not text:
            return []

        matches = list(_FULL_COMMIT_RE.finditer(text))
        if matches:
            drafts: list[EvidenceDraft] = []
            for idx, match in enumerate(matches):
                start = match.start()
                end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
                block = text[start:end].strip()
                sha = match.group(1)
                meta: dict[str, Any] = {"sha": sha}
                author_match = _AUTHOR_RE.search(block)
                if author_match:
                    meta["author"] = author_match.group(1).strip()
                ts = None
                date_match = _DATE_RE.search(block)
                if date_match:
                    parsed = _parse_git_date(date_match.group(1))
                    if parsed is not None:
                        ts, assumed = parsed
                        if assumed:
                            meta["timezone_assumed"] = "UTC"
                drafts.append(
                    EvidenceDraft(
                        source=result.source_name,
                        kind="git_commit",
                        content=block,
                        timestamp=ts,
                        reference=f"{result.reference} [commit {sha[:12]}]",
                        metadata=meta,
                    )
                )
            return drafts

        # Fallback: --oneline format.
        drafts = []
        for line in text.splitlines():
            m = _ONELINE_RE.match(line.strip())
            if m:
                sha, msg = m.group(1), m.group(2)
                drafts.append(
                    EvidenceDraft(
                        source=result.source_name,
                        kind="git_commit",
                        content=msg,
                        timestamp=None,
                        reference=f"{result.reference} [commit {sha[:12]}]",
                        metadata={"sha": sha},
                    )
                )
        return drafts
