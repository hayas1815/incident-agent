"""Pure timestamp parsing helpers normalized to UTC."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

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
_OFFSET_RE = re.compile(r"^([+-])(\d{2}):(\d{2})$")


@dataclass(frozen=True)
class ParsedTimestamp:
    """Detailed UTC timestamp parse result with assumption label and DST/error notes."""

    dt: datetime
    timezone_assumed: str | None = None
    timezone_note: str | None = None
    timezone_error: str | None = None


def resolve_timezone(tz_name: str | None) -> tuple[tzinfo | None, str | None, str | None]:
    """Resolve ``tz_name`` (``UTC``, ``±HH:MM``, or IANA name) to ``(tzinfo, label, error)``."""
    if tz_name is None:
        return None, None, None
    cleaned = tz_name.strip()
    if not cleaned:
        return None, None, "timezone hint must not be empty"
    if cleaned.upper() == "UTC":
        return timezone.utc, "UTC (manifest hint)", None
    offset_match = _OFFSET_RE.match(cleaned)
    if offset_match:
        sign = 1 if offset_match.group(1) == "+" else -1
        hours = int(offset_match.group(2))
        minutes = int(offset_match.group(3))
        if hours > 23 or minutes > 59:
            return None, None, f"invalid UTC offset timezone hint: {cleaned!r}"
        return (
            timezone(sign * timedelta(hours=hours, minutes=minutes)),
            f"{cleaned} (manifest hint)",
            None,
        )
    try:
        return ZoneInfo(cleaned), f"{cleaned} (manifest hint)", None
    except (ZoneInfoNotFoundError, ValueError, KeyError):
        return None, None, f"invalid or unavailable timezone hint: {cleaned!r}"


def _localize_naive(
    naive: datetime,
    default_timezone: str | None,
) -> ParsedTimestamp:
    if default_timezone is None:
        return ParsedTimestamp(dt=naive.replace(tzinfo=timezone.utc), timezone_assumed="UTC")

    tz, label, err = resolve_timezone(default_timezone)
    if err is not None or tz is None or label is None:
        return ParsedTimestamp(
            dt=naive.replace(tzinfo=timezone.utc),
            timezone_assumed="UTC",
            timezone_error=err,
        )

    dt_f0 = naive.replace(tzinfo=tz, fold=0)
    dt_f1 = naive.replace(tzinfo=tz, fold=1)
    utc_f0 = dt_f0.astimezone(timezone.utc)
    utc_f1 = dt_f1.astimezone(timezone.utc)

    note: str | None = None
    if utc_f0 != utc_f1:
        note = "dst_ambiguous_fold_0"
    else:
        round_trip = utc_f0.astimezone(tz).replace(tzinfo=None)
        if round_trip != naive:
            note = "dst_nonexistent_adjusted"

    return ParsedTimestamp(dt=utc_f0, timezone_assumed=label, timezone_note=note)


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


def parse_timestamp_in_line_detailed(
    line: str,
    *,
    default_year: int = 2026,
    default_timezone: str | None = None,
) -> ParsedTimestamp | None:
    """Extract the first timestamp in ``line`` with full assumption/DST/error metadata."""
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
                return _localize_naive(dt, default_timezone)
            return ParsedTimestamp(dt=dt.astimezone(timezone.utc), timezone_assumed=None)

    syslog_match = _SYSLOG_RE.match(line.lstrip())
    if syslog_match:
        try:
            naive = datetime.strptime(
                f"{default_year} {syslog_match.group(1)}",
                "%Y %b %d %H:%M:%S",
            )
            return _localize_naive(naive, default_timezone)
        except ValueError:
            pass

    lead_epoch = _EPOCH_LEADING_RE.match(line)
    if lead_epoch:
        dt = _epoch_to_utc(lead_epoch.group(1))
        if dt is not None:
            return ParsedTimestamp(dt=dt, timezone_assumed=None)

    key_epoch = _EPOCH_KEY_RE.search(line)
    if key_epoch:
        dt = _epoch_to_utc(key_epoch.group(1))
        if dt is not None:
            return ParsedTimestamp(dt=dt, timezone_assumed=None)

    return None


def parse_timestamp_value_detailed(
    value: object,
    *,
    default_year: int = 2026,
    default_timezone: str | None = None,
) -> ParsedTimestamp | None:
    """Parse a structured timestamp value with full assumption/DST/error metadata."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        dt = _epoch_to_utc(str(int(value)))
        return ParsedTimestamp(dt=dt, timezone_assumed=None) if dt is not None else None
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    if not stripped:
        return None
    if stripped.isdigit() and len(stripped) in (10, 13):
        dt = _epoch_to_utc(stripped)
        return ParsedTimestamp(dt=dt, timezone_assumed=None) if dt is not None else None
    return parse_timestamp_in_line_detailed(
        stripped,
        default_year=default_year,
        default_timezone=default_timezone,
    )


def parse_timestamp_value(
    value: object,
    *,
    default_year: int = 2026,
    default_timezone: str | None = None,
) -> tuple[datetime, bool] | None:
    """Parse a structured timestamp value (e.g., from a JSON key) to UTC.

    Returns ``(utc_datetime, timezone_assumed_flag)`` or ``None``.
    """
    parsed = parse_timestamp_value_detailed(
        value,
        default_year=default_year,
        default_timezone=default_timezone,
    )
    if parsed is None:
        return None
    return parsed.dt, parsed.timezone_assumed is not None


def parse_timestamp_in_line(
    line: str,
    *,
    default_year: int = 2026,
    default_timezone: str | None = None,
) -> tuple[datetime, bool] | None:
    """Extract the first timestamp from a log line normalized to UTC.

    Returns ``(utc_datetime, timezone_assumed_flag)`` or ``None``.
    Epoch timestamps are accepted only as the leading token or after a key
    named ``ts``, ``time``, or ``timestamp`` (years 2000-2100) and are never
    shifted by ``default_timezone``.
    """
    parsed = parse_timestamp_in_line_detailed(
        line,
        default_year=default_year,
        default_timezone=default_timezone,
    )
    if parsed is None:
        return None
    return parsed.dt, parsed.timezone_assumed is not None
