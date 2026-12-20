"""Pure, deterministic timeline builder and ordering caveat detector.

Built solely from ledger ``Evidence`` objects. Performs no file, network,
or subprocess I/O. Every ``TimelineEvent`` cites ledger evidence IDs.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Sequence

from agent.schemas import Evidence, TimelineEvent

MAX_DESCRIPTION_LEN = 160

_MUTATING_VERBS = (
    "set",
    "update",
    "create",
    "delete",
    "remove",
    "disable",
    "enable",
    "grant",
    "revoke",
    "patch",
    "deploy",
    "rename",
    "alter",
    "insert",
    "restart",
    "rotate",
)
_MUTATING_VERB_RE = re.compile(
    rf"(?i)^(?:{'|'.join(_MUTATING_VERBS)})(?=[A-Z_ -]|$)"
)
_ACTION_META_KEYS = ("action", "method", "methodname", "event")
_DIFF_MARKER_RE = re.compile(r"(?m)^(?:diff --git |@@ |\+\+\+ )")


@dataclass(frozen=True)
class ChangeCandidate:
    """Candidate change event within a lookback window before a target timestamp."""

    event: TimelineEvent
    reason: str


def _parse_iso_utc(raw: object) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    norm = raw.strip()
    if norm.endswith("Z"):
        norm = norm[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(norm)
    except ValueError:
        return None
    if dt.tzinfo is None or dt.utcoffset() is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _evidence_span(ev: Evidence) -> tuple[datetime, datetime] | None:
    start = _parse_iso_utc(ev.metadata.get("first_timestamp")) or ev.timestamp
    end = _parse_iso_utc(ev.metadata.get("last_timestamp")) or start
    if start is None:
        return None
    if end is None or end < start:
        end = start
    return start, end


def _git_commit_summary(ev: Evidence) -> str | None:
    raw_sha = ev.metadata.get("sha")
    short_sha = str(raw_sha)[:10] if isinstance(raw_sha, str) and raw_sha.strip() else ""
    lines = ev.content.splitlines()
    if not short_sha and lines:
        first = lines[0].strip()
        if first.startswith("commit "):
            short_sha = first.split(None, 1)[1][:10]

    # Commit subject is the first non-empty line after the header block's blank line.
    subject = ""
    saw_blank = False
    for line in lines:
        if not saw_blank:
            if not line.strip():
                saw_blank = True
            continue
        if line.strip():
            subject = line.strip()
            break
    if not subject and lines:
        subject = lines[0].strip()

    if short_sha and subject:
        return f"{short_sha} {subject}"
    return subject or short_sha or None


def _build_description(ev: Evidence, start: datetime, end: datetime) -> str:
    parts: list[str] = [ev.kind]
    meta = ev.metadata
    for key in ("component", "severity", "level", "actor", "action"):
        val = meta.get(key)
        if isinstance(val, str) and val.strip():
            parts.append(f"{key}={val.strip()}")

    span_seconds = int((end - start).total_seconds())
    if span_seconds > 0:
        parts.append(f"span={span_seconds}s")

    if ev.kind == "git_commit":
        summary = _git_commit_summary(ev) or ""
    else:
        summary = next(
            (ln.strip() for ln in ev.content.splitlines() if ln.strip()),
            "",
        )
    prefix = " | ".join(parts)
    desc = f"{prefix}: {summary}" if summary else prefix
    if len(desc) > MAX_DESCRIPTION_LEN:
        return desc[: MAX_DESCRIPTION_LEN - 3] + "..."
    return desc


def build_timeline(
    evidence: Sequence[Evidence],
) -> tuple[list[TimelineEvent], list[str]]:
    """Build deterministic ``TimelineEvent`` entries sorted by ``(start_ts, id)``.

    Returns ``(events, untimed_ids)``. Evidence without a timestamp is reported
    in ``untimed_ids``, never dropped silently.
    """
    timed: list[tuple[datetime, str, TimelineEvent]] = []
    untimed: list[str] = []

    for ev in evidence:
        span = _evidence_span(ev)
        if span is None:
            untimed.append(ev.id)
            continue
        start, end = span
        event = TimelineEvent(
            timestamp=start,
            description=_build_description(ev, start, end),
            evidence_ids=[ev.id],
        )
        timed.append((start, ev.id, event))

    timed.sort(key=lambda item: (item[0], item[1]))
    untimed.sort()
    return [item[2] for item in timed], untimed


def events_between(
    timeline: Sequence[TimelineEvent],
    start: datetime,
    end: datetime,
) -> list[TimelineEvent]:
    """Return events with ``start <= event.timestamp <= end``."""
    return [ev for ev in timeline if start <= ev.timestamp <= end]


def events_before(
    timeline: Sequence[TimelineEvent],
    ts: datetime,
    window: timedelta,
) -> list[TimelineEvent]:
    """Return events in ``[ts - window, ts]``."""
    lower = ts - window
    return [ev for ev in timeline if lower <= ev.timestamp <= ts]


def _change_reason(ev: Evidence) -> str | None:
    if ev.kind == "git_commit":
        return "git_commit"
    if ev.kind == "config" or _DIFF_MARKER_RE.search(ev.content):
        return "config_or_diff"
    for key, val in ev.metadata.items():
        if key.lower() in _ACTION_META_KEYS and isinstance(val, str):
            match = _MUTATING_VERB_RE.match(val.strip())
            if match:
                return f"mutating_action:{match.group(0).lower()}"
    return None


def change_candidates(
    timeline: Sequence[TimelineEvent],
    evidence: Sequence[Evidence],
    before_ts: datetime,
    window: timedelta,
) -> list[ChangeCandidate]:
    """Return change-type events within ``[before_ts - window, before_ts]``.

    Sorted nearest to ``before_ts`` first. Uses generic criteria only.
    """
    ev_by_id = {ev.id: ev for ev in evidence}
    candidates: list[ChangeCandidate] = []
    for event in events_before(timeline, before_ts, window):
        reason: str | None = None
        for ev_id in event.evidence_ids:
            ev = ev_by_id.get(ev_id)
            if ev is not None:
                reason = _change_reason(ev)
                if reason is not None:
                    break
        if reason is not None:
            candidates.append(ChangeCandidate(event=event, reason=reason))

    candidates.sort(
        key=lambda c: (before_ts - c.event.timestamp, c.event.evidence_ids[0])
    )
    return candidates


def ordering_caveats(
    evidence: Sequence[Evidence],
    *,
    focus_ts: datetime | None = None,
    focus_window: timedelta = timedelta(hours=2),
    focus_ids: set[str] | None = None,
) -> tuple[str, ...]:
    """Return plain-language caveats for mixed timezones, manifest hints, and overlapping spans.

    Never reorders silently. Overlapping spans are aggregated into one summary
    line with at most 3 examples.
    """
    caveats: list[str] = []
    assumed_ids: list[str] = []
    explicit_ids: list[str] = []
    hint_zones: set[str] = set()
    spans: list[tuple[str, datetime, datetime]] = []

    for ev in evidence:
        span = _evidence_span(ev)
        if span is None:
            continue
        start, end = span
        spans.append((ev.id, start, end))
        tz_assumed = ev.metadata.get("timezone_assumed")
        if isinstance(tz_assumed, str) and tz_assumed.strip():
            assumed_ids.append(ev.id)
            if "(manifest hint)" in tz_assumed:
                hint_zones.add(tz_assumed)
        else:
            explicit_ids.append(ev.id)

    assumed_ids.sort()
    explicit_ids.sort()

    if assumed_ids and explicit_ids:
        if hint_zones:
            clean_zones = sorted(
                z.removesuffix(" (manifest hint)").strip() for z in hint_zones
            )
            zones_str = ", ".join(clean_zones)
            caveats.append(
                f"Mixed timezone basis (uncertainty reduced by manifest hint {zones_str}): "
                f"a single declared zone was applied to un-zoned evidence {assumed_ids}; "
                f"explicit-zone evidence: {explicit_ids}."
            )
        else:
            caveats.append(
                f"Mixed timezone basis: assumed-zone evidence {assumed_ids} coexists with "
                f"explicit-zone evidence {explicit_ids}; ordering between the groups is uncertain."
            )
    elif hint_zones:
        clean_zones = sorted(
            z.removesuffix(" (manifest hint)").strip() for z in hint_zones
        )
        zones_str = ", ".join(clean_zones)
        caveats.append(
            f"A single declared zone ({zones_str}) from the manifest hint was applied to "
            f"all evidence without an explicit zone: {assumed_ids}."
        )

    def _in_focus(ev_id: str, start: datetime, end: datetime) -> bool:
        if focus_ts is None and focus_ids is None:
            return True
        if focus_ids is not None and ev_id in focus_ids:
            return True
        if focus_ts is not None:
            lo = focus_ts - focus_window
            hi = focus_ts + focus_window
            return start <= hi and end >= lo
        return False

    # Aggregate overlapping chunk spans (at most 3 examples).
    spans.sort(key=lambda s: (s[1], s[0]))
    overlap_pairs: list[str] = []
    for id_a, start_a, end_a in spans:
        if end_a <= start_a:
            continue
        for id_b, start_b, end_b in spans:
            if id_a == id_b:
                continue
            if start_a <= start_b <= end_a:
                if _in_focus(id_a, start_a, end_a) or _in_focus(id_b, start_b, end_b):
                    overlap_pairs.append(f"{id_b} inside {id_a}")
    unique_pairs = sorted(set(overlap_pairs))
    if unique_pairs:
        examples = ", ".join(unique_pairs[:3])
        caveats.append(
            f"Overlapping time span ({len(unique_pairs)} overlapping pairs; examples: {examples}): "
            "ordering within that window is unresolved; a narrower line-level search is needed."
        )

    return tuple(caveats)


def timeline_to_json(
    timeline: Sequence[TimelineEvent],
    untimed_ids: Sequence[str],
) -> str:
    """Return canonical deterministic JSON for ``(timeline, untimed_ids)``."""
    payload = {
        "events": [ev.model_dump(mode="json") for ev in timeline],
        "untimed_ids": list(untimed_ids),
    }
    return json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False)
