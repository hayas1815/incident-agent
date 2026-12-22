"""Prompt building and template loading helpers for llm/."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Sequence

from agent.schemas import Evidence
from safety.envelope import UNTRUSTED_DATA_NOTICE, wrap_untrusted

_PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"


def hash_text(text: str) -> str:
    """Return the deterministic SHA-256 hex digest of ``text``."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_prompt_template(name: str) -> tuple[str, str]:
    """Load a plain-text prompt template from ``llm/prompts/`` and return ``(text, sha256)``."""
    if not name or "/" in name or "\\" in name or ".." in name:
        raise ValueError(f"Invalid prompt template name: {name!r}")
    path = (_PROMPTS_DIR / name).resolve(strict=True)
    if not path.is_relative_to(_PROMPTS_DIR):
        raise ValueError(f"Prompt template escapes prompts directory: {name!r}")
    text = path.read_text(encoding="utf-8")
    return text, hash_text(text)


def wrap_derived_text(
    source_id: str,
    source: str,
    text: str,
    *,
    include_notice: bool = False,
) -> str:
    """Wrap evidence-derived text (e.g., timeline descriptions) in an untrusted envelope."""
    wrapped = wrap_untrusted(source_id, source, text)
    if include_notice:
        return f"{UNTRUSTED_DATA_NOTICE}\n\n{wrapped}"
    return wrapped


def build_untrusted_block(evidence: Sequence[Evidence]) -> str:
    """Always prepend ``UNTRUSTED_DATA_NOTICE`` and wrap every ``Evidence`` item."""
    parts = [UNTRUSTED_DATA_NOTICE]
    for ev in evidence:
        parts.append(wrap_untrusted(ev.id, ev.source, ev.content))
    return "\n\n".join(parts)
