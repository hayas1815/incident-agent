"""Safety pipeline: mask first, then scan masked text (never neutralizes)."""

from __future__ import annotations

from typing import Any

from agent.schemas import Evidence, InjectionFlag, Signal
from safety.injection_scan import scan_text
from safety.masker import MaskSession, mask_text, mask_value


def _scan_value(source_id: str, value: Any) -> list[InjectionFlag]:
    if isinstance(value, str):
        return scan_text(source_id, value)
    if isinstance(value, (list, tuple)):
        flags: list[InjectionFlag] = []
        for item in value:
            flags.extend(_scan_value(source_id, item))
        return flags
    if isinstance(value, dict):
        flags = []
        for item in value.values():
            flags.extend(_scan_value(source_id, item))
        return flags
    return []


def sanitize_evidence(
    evidence: Evidence,
    session: MaskSession,
) -> tuple[Evidence, list[InjectionFlag], int]:
    """Return a newly validated masked ``Evidence``, flags, and mask count."""
    masked_content, content_count = mask_text(evidence.content, session)
    masked_metadata, metadata_count = mask_value(evidence.metadata, session)
    sanitized = Evidence.model_validate(
        {
            **evidence.model_dump(),
            "content": masked_content,
            "metadata": masked_metadata,
        }
    )
    flags = scan_text(evidence.id, masked_content) + _scan_value(
        evidence.id, masked_metadata
    )
    return sanitized, flags, content_count + metadata_count


def sanitize_signal(
    signal: Signal,
    session: MaskSession,
) -> tuple[Signal, list[InjectionFlag], int]:
    """Return a newly validated masked ``Signal``, flags, and mask count."""
    masked_summary, summary_count = mask_text(signal.summary, session)
    masked_metadata, metadata_count = mask_value(signal.metadata, session)
    sanitized = Signal.model_validate(
        {
            **signal.model_dump(),
            "summary": masked_summary,
            "metadata": masked_metadata,
        }
    )
    flags = scan_text(signal.id, masked_summary) + _scan_value(
        signal.id, masked_metadata
    )
    return sanitized, flags, summary_count + metadata_count
