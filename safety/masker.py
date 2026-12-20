"""Deterministic, in-memory masking for secrets and personal data.

All masking uses a caller-owned ``MaskSession`` (one per incident). The session
retains only HMAC-SHA256 digests keyed with a random per-instance in-memory key;
raw secret values are never stored, logged, serialized, or emitted.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from typing import Any

_PLACEHOLDER_RE = re.compile(r"^\[MASKED:[A-Z_]+#\d+\]$")
_BEARER_PLACEHOLDER_RE = re.compile(r"(?i)^Bearer\s+\[MASKED:[A-Z_]+#\d+\]$")
_SKIP_LITERALS = frozenset({"", "null", "none", "true", "false"})

_EXCLUDED_KEY_PREFIXES = (
    "max_",
    "min_",
    "num_",
    "total_",
    "prompt_",
    "completion_",
    "input_",
    "output_",
)
_EXCLUDED_KEY_SUFFIXES = (
    "_name",
    "_id",
    "_path",
    "_ref",
    "_count",
    "_len",
    "_length",
    "_limit",
    "_size",
    "_type",
    "_ttl",
    "_expiry",
    "_expires",
    "_uri",
    "_url",
    "_file",
    "_env",
)
_SENSITIVE_KEY_WORDS = (
    "password",
    "passwd",
    "pwd",
    "secret",
    "secret_key",
    "access_key",
    "token",
    "api_key",
    "apikey",
    "authorization",
    "private_key",
    "privatekey",
    "passphrase",
    "cookie",
    "set_cookie",
    "credential",
    "credentials",
    "ssn",
    "national_id",
)

# 1. Multi-line PEM private key blocks.
_PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----"
    r".*?"
    r"-----END (?:[A-Z0-9 ]+ )?PRIVATE KEY-----",
    re.DOTALL,
)

# 2. Connection-string passwords: scheme://user:pass@host.
_CONN_PASSWORD_RE = re.compile(
    r"([a-zA-Z][a-zA-Z0-9+.-]*://[^:/\s@]+:)([^@\s\"'`]+)(@)"
)

# 3. Bearer tokens.
_BEARER_RE = re.compile(r"(?i)(\bBearer\s+)([A-Za-z0-9._~+/=-]{8,})")

# 4. JWTs (three base64url segments starting with eyJ).
_JWT_RE = re.compile(
    r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"
)

# 5. Prefixed cloud / API access-key-like IDs (no broad random-string rule).
_CLOUD_KEY_RE = re.compile(r"\b(?:AKIA|ASIA|ABIA|ACCA)[0-9A-Z]{16}\b")
_PREFIXED_TOKEN_RE = re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")
_API_KEY_PREFIX_RE = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{16,}|AIza[0-9A-Za-z_-]{30,})\b"
)

# 6. Generic credential assignments: "key": "value", key="value", key=value.
_QUOTED_PAIR_RE = re.compile(
    r"(?P<prefix>[\"'](?P<key>[A-Za-z0-9_.-]+)[\"']\s*[:=]\s*(?P<quote>[\"']))"
    r"(?P<val>(?:\\.|(?!(?P=quote))[^\\\r\n])*)"
    r"(?P=quote)"
)
_UNQUOTED_KEY_QUOTED_VAL_RE = re.compile(
    r"(?P<prefix>\b(?P<key>[A-Za-z0-9_-]+)\s*[:=]\s*(?P<quote>[\"']))"
    r"(?P<val>(?:\\.|(?!(?P=quote))[^\\\r\n])*)"
    r"(?P=quote)"
)
_UNQUOTED_PAIR_RE = re.compile(
    r"(?P<prefix>\b(?P<key>[A-Za-z0-9_-]+)\s*[:=]\s*)"
    r"(?!Bearer\s+\[MASKED:)(?!\[MASKED:[A-Z_]+#\d+\])"
    r"(?P<val>[^\s,;}\]>\"']+)"
)

# 7. Emails (machine .gserviceaccount.com identities are kept readable).
_EMAIL_RE = re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")

# 8. Credit card candidates (further checked for IIN prefix, grouping, and Luhn).
_CARD_CANDIDATE_RE = re.compile(
    r"(?<![\dA-Za-z_.-])(?:\d[ -]?){12,18}\d(?![\dA-Za-z_.-])"
)
_VALID_CARD_GROUPINGS = frozenset({
    (4, 4, 4, 4),
    (4, 6, 5),
    (4, 6, 4),
    (4, 4, 4, 1),
    (4, 4, 4, 4, 3),
    (4, 5, 4),
})

# 9. National-ID-like numbers (e.g., XXX-XX-XXXX).
_NATIONAL_ID_RE = re.compile(r"(?<![\dA-Za-z_-])\d{3}-\d{2}-\d{4}(?![\dA-Za-z_-])")

# 10. Phone numbers (international +cc..., context-tagged mobile/10-digit, or local formatted).
_PHONE_INTL_RE = re.compile(
    r"(?<![\w/])("
    r"\+[1-9]\d{0,2}(?:[\s.-]*\(\d{1,5}\)(?:[\s.-]+\d{1,6}){1,4}|(?:[\s.-]+\d{1,6}){1,5})"
    r"|\+[1-9]\d{9,14}"
    r")(?![\w/-])"
)
_PHONE_LOCAL_RE = re.compile(
    r"(?<![\dA-Za-z_/-])((?:\(\d{3}\)\s*|\d{3}[-.\s])\d{3}[-.\s]\d{4})(?![\dA-Za-z_/-])"
)
_PHONE_CONTEXT_WORD_RE = re.compile(
    r"(?i)\b(?:phone|mobile|mob|tel|telephone|call|contact|whatsapp)\b"
)
_PHONE_CONTEXT_NUM_RE = re.compile(
    r"(?<![\dA-Za-z_/-])((?:(?:91|0)[\s.-]?)?[6-9]\d{4}[\s-]?\d{5})(?![\dA-Za-z_/-])"
)


class MaskSession:
    """Per-incident opaque mapping from keyed secret digests to placeholders."""

    __slots__ = ("_key", "_mapping", "_counters")

    def __init__(self) -> None:
        self._key = secrets.token_bytes(32)
        self._mapping: dict[tuple[str, bytes], str] = {}
        self._counters: dict[str, int] = {}

    def placeholder_for(self, kind: str, value: str) -> str:
        """Return deterministic ``[MASKED:<KIND>#<N>]`` for ``(kind, value)``."""
        digest = hmac.new(self._key, value.encode("utf-8"), hashlib.sha256).digest()
        cache_key = (kind, digest)
        existing = self._mapping.get(cache_key)
        if existing is not None:
            return existing
        next_num = self._counters.get(kind, 0) + 1
        self._counters[kind] = next_num
        placeholder = f"[MASKED:{kind}#{next_num}]"
        self._mapping[cache_key] = placeholder
        return placeholder

    def __repr__(self) -> str:
        return "<MaskSession (opaque)>"

    def __str__(self) -> str:
        return "<MaskSession (opaque)>"

    def __getstate__(self) -> Any:
        raise TypeError("MaskSession cannot be serialized or pickled")

    def __reduce__(self) -> Any:
        raise TypeError("MaskSession cannot be serialized or pickled")

    def __reduce_ex__(self, protocol: Any) -> Any:
        raise TypeError("MaskSession cannot be serialized or pickled")

    def __copy__(self) -> Any:
        raise TypeError("MaskSession cannot be copied")

    def __deepcopy__(self, memo: Any) -> Any:
        raise TypeError("MaskSession cannot be copied")


def _is_already_masked(value: str) -> bool:
    stripped = value.strip()
    return bool(
        _PLACEHOLDER_RE.match(stripped) or _BEARER_PLACEHOLDER_RE.match(stripped)
    )


def _is_sensitive_key(key: str) -> bool:
    norm = key.strip().lower().replace("-", "_")
    if not norm:
        return False
    if norm.startswith(_EXCLUDED_KEY_PREFIXES) or norm.endswith(_EXCLUDED_KEY_SUFFIXES):
        return False
    return any(
        norm == word or norm.endswith("_" + word) for word in _SENSITIVE_KEY_WORDS
    )


def _luhn_valid(digits: str) -> bool:
    total = 0
    reverse = digits[::-1]
    for idx, ch in enumerate(reverse):
        num = ord(ch) - 48
        if idx % 2 == 1:
            num *= 2
            if num > 9:
                num -= 9
        total += num
    return total % 10 == 0


def _has_valid_iin(digits: str) -> bool:
    length = len(digits)
    if digits.startswith("4") and length in (13, 16, 19):
        return True
    if length == 16 and (
        51 <= int(digits[:2]) <= 55 or 2221 <= int(digits[:4]) <= 2720
    ):
        return True
    if length == 15 and digits[:2] in ("34", "37"):
        return True
    if length in (16, 19) and (
        digits.startswith("6011")
        or digits.startswith("65")
        or 644 <= int(digits[:3]) <= 649
    ):
        return True
    if length == 14 and (
        300 <= int(digits[:3]) <= 305 or digits[:2] in ("36", "38")
    ):
        return True
    if length == 16 and 3528 <= int(digits[:4]) <= 3589:
        return True
    return False


def _has_valid_card_grouping(raw: str) -> bool:
    if " " not in raw and "-" not in raw:
        return True
    if " " in raw and "-" in raw:
        return False
    sep = " " if " " in raw else "-"
    groups = tuple(len(part) for part in raw.split(sep))
    return groups in _VALID_CARD_GROUPINGS


def mask_text(text: str, session: MaskSession) -> tuple[str, int]:
    """Mask secrets and personal data in ``text`` using ``session``."""
    count = 0

    def _replace_whole(kind: str, match: re.Match[str]) -> str:
        nonlocal count
        raw = match.group(0)
        if _is_already_masked(raw):
            return raw
        count += 1
        return session.placeholder_for(kind, raw)

    # 1. Private key blocks.
    text = _PRIVATE_KEY_RE.sub(lambda m: _replace_whole("PRIVATE_KEY", m), text)

    # 2. Connection-string passwords.
    def _replace_conn(match: re.Match[str]) -> str:
        nonlocal count
        password = match.group(2)
        if _is_already_masked(password):
            return match.group(0)
        count += 1
        return f"{match.group(1)}{session.placeholder_for('CONN_PASSWORD', password)}{match.group(3)}"

    text = _CONN_PASSWORD_RE.sub(_replace_conn, text)

    # 3. Bearer tokens.
    def _replace_bearer(match: re.Match[str]) -> str:
        nonlocal count
        token = match.group(2)
        if _is_already_masked(token):
            return match.group(0)
        count += 1
        return f"{match.group(1)}{session.placeholder_for('BEARER', token)}"

    text = _BEARER_RE.sub(_replace_bearer, text)

    # 4. JWTs.
    text = _JWT_RE.sub(lambda m: _replace_whole("JWT", m), text)

    # 5. Prefixed cloud / API keys and tokens.
    text = _CLOUD_KEY_RE.sub(lambda m: _replace_whole("CLOUD_KEY", m), text)
    text = _PREFIXED_TOKEN_RE.sub(lambda m: _replace_whole("TOKEN", m), text)
    text = _API_KEY_PREFIX_RE.sub(lambda m: _replace_whole("API_KEY", m), text)

    # 6. Generic credential assignments.
    def _replace_quoted_pair(match: re.Match[str]) -> str:
        nonlocal count
        key = match.group("key")
        val = match.group("val")
        if (
            not _is_sensitive_key(key)
            or val.strip().lower() in _SKIP_LITERALS
            or _is_already_masked(val)
        ):
            return match.group(0)
        count += 1
        placeholder = session.placeholder_for("SECRET", val)
        return f"{match.group('prefix')}{placeholder}{match.group('quote')}"

    def _replace_unquoted_pair(match: re.Match[str]) -> str:
        nonlocal count
        key = match.group("key")
        val = match.group("val")
        if (
            not _is_sensitive_key(key)
            or val.strip().lower() in _SKIP_LITERALS
            or _is_already_masked(val)
        ):
            return match.group(0)
        count += 1
        placeholder = session.placeholder_for("SECRET", val)
        return f"{match.group('prefix')}{placeholder}"

    text = _QUOTED_PAIR_RE.sub(_replace_quoted_pair, text)
    text = _UNQUOTED_KEY_QUOTED_VAL_RE.sub(_replace_quoted_pair, text)
    text = _UNQUOTED_PAIR_RE.sub(_replace_unquoted_pair, text)

    # 7. Human-style emails (.gserviceaccount.com stays readable).
    def _replace_email(match: re.Match[str]) -> str:
        nonlocal count
        raw = match.group(0)
        domain = raw.rsplit("@", 1)[1].lower()
        if domain.endswith(".gserviceaccount.com"):
            return raw
        count += 1
        return session.placeholder_for("EMAIL", raw)

    text = _EMAIL_RE.sub(_replace_email, text)

    # 8. Credit-card numbers (IIN + valid grouping + Luhn check).
    def _replace_card(match: re.Match[str]) -> str:
        nonlocal count
        raw = match.group(0)
        if not _has_valid_card_grouping(raw):
            return raw
        digits = raw.replace(" ", "").replace("-", "")
        if not _has_valid_iin(digits) or not _luhn_valid(digits):
            return raw
        count += 1
        return session.placeholder_for("CREDIT_CARD", digits)

    text = _CARD_CANDIDATE_RE.sub(_replace_card, text)

    # 9. National-ID-like numbers.
    text = _NATIONAL_ID_RE.sub(lambda m: _replace_whole("NATIONAL_ID", m), text)

    # 10. Phone numbers.
    def _replace_intl_phone(match: re.Match[str]) -> str:
        nonlocal count
        raw = match.group(1)
        digits = re.sub(r"\D", "", raw)
        if not (8 <= len(digits) <= 15):
            return raw
        count += 1
        return session.placeholder_for("PHONE", raw)

    text = _PHONE_INTL_RE.sub(_replace_intl_phone, text)
    text = _PHONE_LOCAL_RE.sub(lambda m: _replace_whole("PHONE", m), text)

    lines_out: list[str] = []
    for line in text.splitlines(keepends=True):
        ctx_match = _PHONE_CONTEXT_WORD_RE.search(line)
        if ctx_match is not None:
            prefix = line[: ctx_match.end()]
            rest = line[ctx_match.end() :]
            rest = _PHONE_CONTEXT_NUM_RE.sub(
                lambda m: _replace_whole("PHONE", m), rest
            )
            line = prefix + rest
        lines_out.append(line)
    text = "".join(lines_out)

    return text, count


def mask_value(obj: Any, session: MaskSession) -> tuple[Any, int]:
    """Recursively mask every string inside dicts, lists, and tuples."""
    if isinstance(obj, str):
        return mask_text(obj, session)
    if isinstance(obj, list):
        total = 0
        out: list[Any] = []
        for item in obj:
            masked_item, delta = mask_value(item, session)
            out.append(masked_item)
            total += delta
        return out, total
    if isinstance(obj, tuple):
        total = 0
        items: list[Any] = []
        for item in obj:
            masked_item, delta = mask_value(item, session)
            items.append(masked_item)
            total += delta
        return tuple(items), total
    if isinstance(obj, dict):
        total = 0
        out_dict: dict[Any, Any] = {}
        for key, value in obj.items():
            if isinstance(key, str) and _is_sensitive_key(key):
                if isinstance(value, str):
                    if (
                        value.strip().lower() in _SKIP_LITERALS
                        or _is_already_masked(value)
                    ):
                        out_dict[key] = value
                    else:
                        out_dict[key] = session.placeholder_for("SECRET", value)
                        total += 1
                    continue
            masked_val, delta = mask_value(value, session)
            out_dict[key] = masked_val
            total += delta
        return out_dict, total
    return obj, 0
