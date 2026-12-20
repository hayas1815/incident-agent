"""Pure timestamp parsing helpers normalized to UTC."""

from __future__ import annotations

import re
from datetime import datetime, timezone

_EPOCH_MIN_SEC = 946_684_800       # 2000-01-01T00:00:00Z
_EPOCH_MAX_SEC = 4_133_980_799     # 2100-12-31T23:59:59Z
_EPOCH_MIN_MS = _EPOCH_MIN_SEC * 1000
_EPOCH_MAX_MS = _EPOCH_MAX_SEC * 1000 + 999

_ISO_RE = re.compile(
    r"\b(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)\b"
)
_SYSLOG_RE = re.compile(
    r"^([A-Z][a-z]{2}\s+\d{1,2}\s+\d{2}:\d{2}:\d{2})\b"
)
_EPOCH_LEADING_RE = re.compile(r"^\s*(\d{10}|\d{13})(?=\s|$|[,;|])")
_EPOCH_KEY_RE = re.compile(
    r"""(?i)(?:^|[\s,{("'])(?:ts|time|timestamp)["']?\s*[:=]\s*["']?(\d{10}|\d{13})(?=$|[\s,}"';|])"""
)


def _epoch_to_utc(raw: str) -> datetime | None:
    try:
        value = int(raw)
    except ValueError:
        return None
    if len(raw) == 10 and _EPOCH_MIN_SEC <= value <= _EPOCH_MAX_SEC:
        return datetime.fromtimestamp(value, tz=timezone.utc)
    if len(raw) == 13 and _EPOCH_MIN_MS <= value <= _EPOCH_MAX_MS:
        return datetime.fromtimestamp(value / 1000.0, tz=timezone.utc)
    return None


def parse_timestamp_value(
    value: object,
    *,
    default_year: int = 2026,
) -> tuple[datetime, bool] | None:
    """Parse a structured timestamp value (e.g., from a JSON key) to UTC.

    Returns ``(utc_datetime, timezone_assumed)`` or ``None``.
    """
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        raw = str(int(value))
        dt = _epoch_to_utc(raw)
        if dt is not None:
            return dt, False
        return None
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    if not stripped:
        return None
    if stripped.isdigit() and len(stripped) in (10, 13):
        dt = _epoch_to_utc(stripped)
        if dt is not None:
            return dt, False
        return None
    return parse_timestamp_in_line(stripped, default_year=default_year)


def parse_timestamp_in_line(
    line: str,
    *,
    default_year: int = 2026,
) -> tuple[datetime, bool] | None:
    """Extract the first timestamp from a log line normalized to UTC.

    Returns ``(utc_datetime, timezone_assumed)`` or ``None``.
    Epoch timestamps are accepted only as the leading token or after a key
    named ``ts``, ``time``, or ``timestamp`` (years 2000-2100).
    """
    iso_match = _ISO_RE.search(line)
    if iso_match:
        raw = iso_match.group(1)
        normalized = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
        try:
            dt = datetime.fromisoformat(normalized)
        except ValueError:
            dt = None
        if dt is not None:
            if dt.tzinfo is None or dt.utcoffset() is None:
                return dt.replace(tzinfo=timezone.utc), True
            return dt.astimezone(timezone.utc), False

    syslog_match = _SYSLOG_RE.match(line.lstrip())
    if syslog_match:
        try:
            dt = datetime.strptime(
                f"{default_year} {syslog_match.group(1)}",
                "%Y %b %d %H:%M:%S",
            )
            return dt.replace(tzinfo=timezone.utc), True
        except ValueError:
            pass

    lead_epoch = _EPOCH_LEADING_RE.match(line)
    if lead_epoch:
        dt = _epoch_to_utc(lead_epoch.group(1))
        if dt is not None:
            return dt, False

    key_epoch = _EPOCH_KEY_RE.search(line)
    if key_epoch:
        dt = _epoch_to_utc(key_epoch.group(1))
        if dt is not None:
            return dt, False

    return None
