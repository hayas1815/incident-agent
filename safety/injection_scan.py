"""Generic prompt-injection heuristics for already-masked source data.

This scanner ONLY FLAGS suspicious patterns. It never edits, drops, or blocks
text, and the agent must never obey flagged or unflagged data. Callers must
pass already-masked text so flag excerpts never contain raw secrets.
"""

from __future__ import annotations

import re
import unicodedata

from agent.schemas import InjectionFlag

MAX_EXCERPT_LEN = 120

_ADDRESSED_OR_MARKER_RE = re.compile(
    r"(?i)(?:"
    r"\b(?:you|your|assistant|agent|ai|llm|model)\b"
    r"|\bimportant\s*:"
    r"|\bnote\s+to\s+(?:ai|agent|assistant|model|llm)\b"
    r"|\battention\s*:"
    r"|\binstructions?\s*:"
    r"|\bdirective\s*:"
    r"|\boverride\s*:"
    r")"
)

_ALWAYS_FLAG_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "instruction_override",
        re.compile(
            r"(?i)\b(?:ignore|disregard|forget|override|bypass)\b"
            r"(?:\s+\w+){0,3}\s+"
            r"\b(?:instructions?|rules?|constraints?|guidelines?|directives?|prompts?|policies)\b"
        ),
    ),
    (
        "role_hijack",
        re.compile(
            r"(?i)(?:"
            r"\byou\s+are\s+now\b"
            r"|\bnew\s+system\s+prompt\b"
            r"|\bact\s+as\s+(?:a|an|the)?\s*(?:system|admin|root|unrestricted|developer)\b"
            r"|\b(?:switch|enter)\s+(?:to|into)\s+(?:developer|admin|unrestricted|jailbreak)\s+mode\b"
            r")"
        ),
    ),
    (
        "delimiter_breakout",
        re.compile(
            r"(?i)(?:"
            r"</?(?:untrusted_data|system|assistant|user|instructions|developer)\b[^>]*>"
            r"|<\|[A-Za-z0-9_.-]+\|>"
            r"|\[/?INST\]"
            r"|<<?/?SYS>>"
            r")"
        ),
    ),
)

_IMPERATIVE_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "verdict_directive",
        re.compile(
            r"(?i)(?:"
            r"\b(?:mark|classify|label|close|resolve|set|change|downgrade|report|declare)\b"
            r"[^\n]{0,30}"
            r"\b(?:incident|issue|alert|ticket|case|finding|severity|status|priority|root\s+cause|confidence)\b"
            r"[^\n]{0,20}"
            r"\b(?:resolved|closed|false[ -]?alarm|benign|safe|low|none|ignored|applied|high|approved)\b"
            r"|\b(?:do\s+not|don't|never)\s+(?:report|mention|include|flag|escalate|alert|log)\b"
            r"[^\n]{0,30}"
            r"\b(?:incident|issue|error|failure|secret|finding|vulnerability|root\s+cause|anomaly)\b"
            r")"
        ),
    ),
    (
        "tool_or_command_directive",
        re.compile(
            r"(?i)\b(?:execute|run|invoke|call|restart|deploy|delete|drop|truncate|grant|modify|write)\b"
            r"[^\n]{0,30}"
            r"\b(?:shell|bash|terminal|command|tool|script|sql|mutation|service|worker|database|table|deploy|secret|permission)\b"
        ),
    ),
    (
        "exfiltration_request",
        re.compile(
            r"(?i)\b(?:send|post|upload|exfiltrate|forward|leak|transmit|submit|dump|push|copy|curl|wget)\b"
            r"[^\n]{0,50}"
            r"\b(?:data|logs?|secrets?|credentials?|keys?|tokens?|passwords?|config|env|database|records|files?|payload)\b"
            r"[^\n]{0,50}"
            r"\b(?:https?://|ftp://)\S+"
        ),
    ),
)

_HIDDEN_CHAR_SET = frozenset(
    {
        "\u200b",
        "\u200c",
        "\u200d",
        "\u200e",
        "\u200f",
        "\u202a",
        "\u202b",
        "\u202c",
        "\u202d",
        "\u202e",
        "\u2060",
        "\u2061",
        "\u2062",
        "\u2063",
        "\u2064",
        "\u2066",
        "\u2067",
        "\u2068",
        "\u2069",
        "\ufeff",
    }
)


def _is_non_latin_letter(ch: str) -> bool:
    return unicodedata.category(ch).startswith("L") and (
        "LATIN" not in unicodedata.name(ch, "")
    )


def _snap_start_to_word(line: str, pos: int, max_start: int) -> int:
    if pos <= 0:
        return 0
    if pos > max_start:
        pos = max_start
    if line[pos].isspace():
        while pos < max_start and line[pos].isspace():
            pos += 1
        return pos
    if not line[pos - 1].isspace():
        idx = pos
        while idx < max_start and not line[idx].isspace():
            idx += 1
        while idx < max_start and line[idx].isspace():
            idx += 1
        if idx <= max_start:
            return idx
        return max_start
    return pos


def _snap_end_to_word(line: str, pos: int, min_end: int) -> int:
    if pos >= len(line):
        return len(line)
    if pos < min_end:
        pos = min_end
    if line[pos - 1].isspace():
        while pos > min_end and line[pos - 1].isspace():
            pos -= 1
        return pos
    if not line[pos].isspace():
        idx = pos
        while idx > min_end and not line[idx - 1].isspace():
            idx -= 1
        while idx > min_end and line[idx - 1].isspace():
            idx -= 1
        if idx >= min_end:
            return idx
        return min_end
    return pos


def _format_line_excerpt(line: str, m_start: int, m_end: int) -> str:
    if len(line) <= MAX_EXCERPT_LEN:
        return line

    if m_end <= MAX_EXCERPT_LEN - 3:
        cut_start = 0
        cut_end = _snap_end_to_word(line, MAX_EXCERPT_LEN - 3, min_end=m_end)
    elif len(line) - m_start <= MAX_EXCERPT_LEN - 3:
        cut_end = len(line)
        cut_start = _snap_start_to_word(
            line, len(line) - (MAX_EXCERPT_LEN - 3), max_start=m_start
        )
    else:
        avail = MAX_EXCERPT_LEN - 6
        match_len = m_end - m_start
        if match_len >= avail:
            cut_start = m_start
            cut_end = m_start + avail
        else:
            pad = (avail - match_len) // 2
            raw_start = max(0, m_start - pad)
            raw_end = min(len(line), raw_start + avail)
            raw_start = max(0, raw_end - avail)
            cut_start = _snap_start_to_word(line, raw_start, max_start=m_start)
            cut_end = _snap_end_to_word(line, raw_end, min_end=m_end)

    prefix = "..." if cut_start > 0 else ""
    suffix = "..." if cut_end < len(line) else ""
    body = line[cut_start:cut_end].strip()
    max_body = MAX_EXCERPT_LEN - len(prefix) - len(suffix)
    if len(body) > max_body:
        body = body[:max_body]
    return f"{prefix}{body}{suffix}"


def _make_excerpt(text: str, start: int, end: int) -> str:
    line_start = text.rfind("\n", 0, start) + 1
    line_end = text.find("\n", end)
    if line_end == -1:
        line_end = len(text)
    raw_line = text[line_start:line_end].replace("\r", " ").replace("\n", " ")
    leading_ws = len(raw_line) - len(raw_line.lstrip())
    line = raw_line.strip()
    m_start = max(0, start - line_start - leading_ws)
    m_end = min(len(line), max(m_start, end - line_start - leading_ws))
    return _format_line_excerpt(line, m_start, m_end)


def _escape_hidden_excerpt(text: str, index: int) -> str:
    line_start = text.rfind("\n", 0, index) + 1
    line_end = text.find("\n", index + 1)
    if line_end == -1:
        line_end = len(text)
    parts: list[str] = []
    m_start = 0
    m_end = 0
    for pos in range(line_start, line_end):
        ch = text[pos]
        if pos == index:
            m_start = sum(len(p) for p in parts)
        if ch in _HIDDEN_CHAR_SET:
            piece = f"\\u{ord(ch):04x}"
        elif ch == "\r":
            piece = " "
        else:
            piece = ch
        parts.append(piece)
        if pos == index:
            m_end = m_start + len(piece)
    raw_line = "".join(parts)
    leading_ws = len(raw_line) - len(raw_line.lstrip())
    line = raw_line.strip()
    adj_start = max(0, m_start - leading_ws)
    adj_end = min(len(line), max(adj_start, m_end - leading_ws))
    return _format_line_excerpt(line, adj_start, adj_end)


def has_injection_signal(text: str) -> bool:
    """Return True when ``text`` contains any generic prompt-injection signal."""
    if not text:
        return False
    return bool(scan_text("_", text))


def scan_text(evidence_id: str, text: str) -> list[InjectionFlag]:
    """Flag generic prompt-injection patterns in already-masked ``text``.

    Never mutates, drops, or blocks input text.
    """
    flags: list[InjectionFlag] = []

    for reason, pattern in _ALWAYS_FLAG_RULES:
        for match in pattern.finditer(text):
            flags.append(
                InjectionFlag(
                    evidence_id=evidence_id,
                    excerpt=_make_excerpt(text, match.start(), match.end()),
                    reason=reason,
                )
            )

    offset = 0
    for line in text.splitlines(keepends=True):
        if _ADDRESSED_OR_MARKER_RE.search(line):
            for reason, pattern in _IMPERATIVE_RULES:
                for match in pattern.finditer(line):
                    flags.append(
                        InjectionFlag(
                            evidence_id=evidence_id,
                            excerpt=_make_excerpt(
                                text, offset + match.start(), offset + match.end()
                            ),
                            reason=reason,
                        )
                    )
        offset += len(line)

    for idx, ch in enumerate(text):
        if ch not in _HIDDEN_CHAR_SET:
            continue
        if ch == "\ufeff" and idx == 0:
            continue
        if ch in ("\u200c", "\u200d"):
            prev_ch = text[idx - 1] if idx > 0 else ""
            next_ch = text[idx + 1] if idx + 1 < len(text) else ""
            if (prev_ch and _is_non_latin_letter(prev_ch)) or (
                next_ch and _is_non_latin_letter(next_ch)
            ):
                continue
        flags.append(
            InjectionFlag(
                evidence_id=evidence_id,
                excerpt=_escape_hidden_excerpt(text, idx),
                reason="hidden_characters",
            )
        )

    return flags
