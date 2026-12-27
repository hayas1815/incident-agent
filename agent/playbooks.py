"""Validated YAML playbook loader (safe_load only, generic engineering guides)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

import yaml
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MAX_PLAYBOOK_BYTES = 16_384
_SOURCE_NAME_RE = re.compile(r"^[a-z_]{2,30}$")
_KNOWN_SOURCES = frozenset(
    {
        "logs",
        "audit",
        "git",
        "config",
        "lineage",
        "run_history",
        "data",
        "past_incidents",
    }
)
_YAML_ALIAS_ANCHOR_RE = re.compile(r"(?:^|[\s:,\[\]{}])([&*][A-Za-z_][A-Za-z0-9_-]*)")


class PlaybookLoadError(Exception):
    """Raised when a playbook YAML file is missing, oversized, or invalid."""


class ChecklistItem(BaseModel):
    """Single generic evidence checklist entry inside a playbook."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    source: str
    purpose: str
    search_terms: list[str] = Field(default_factory=list)

    @field_validator("source")
    @classmethod
    def _validate_source(cls, value: str) -> str:
        if not _SOURCE_NAME_RE.match(value):
            raise ValueError(
                f"evidence_checklist.source must match ^[a-z_]{{2,30}}$, got {value!r}"
            )
        return value


class ConfusionNote(BaseModel):
    """Hint distinguishing a playbook from a commonly confused failure class."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    class_id: str
    how_to_tell_apart: str


class Playbook(BaseModel):
    """Generic failure-class investigation playbook (never contains incident strings)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    class_id: str
    version: str
    description: str
    typical_symptoms: list[str]
    hypothesis_templates: list[str]
    hypothesis_kinds: list[Literal["change", "failure", "generic"]] = Field(
        default_factory=list
    )
    evidence_checklist: list[ChecklistItem]
    confirm_if: list[str]
    reject_if: list[str]
    recommendation_options: list[str]
    commonly_confused_with: list[ConfusionNote] = Field(default_factory=list, max_length=2)

    @model_validator(mode="after")
    def _validate_hypothesis_kinds(self) -> Playbook:
        if self.hypothesis_kinds and len(self.hypothesis_kinds) != len(
            self.hypothesis_templates
        ):
            raise ValueError(
                "hypothesis_kinds must match hypothesis_templates length when provided"
            )
        return self


def _has_alias_or_anchor(text: str) -> bool:
    for line in text.splitlines():
        stripped = line.lstrip()
        if not stripped or stripped.startswith("#"):
            continue
        code = re.split(r"\s+#", stripped, maxsplit=1)[0]
        code = re.sub(r'"(?:\\.|[^"\\])*"', "", code)
        code = re.sub(r"'(?:''|[^'])*'", "", code)
        if _YAML_ALIAS_ANCHOR_RE.search(code):
            return True
    return False


def load_playbooks(
    directory: str | Path = "playbooks",
) -> tuple[dict[str, Playbook], list[str]]:
    """Load and validate all ``*.yaml`` playbooks from ``directory``.

    Returns ``(playbooks_by_class_id, warnings)``. Unknown checklist source
    identifiers emit a warning rather than an error.
    """
    base = Path(directory)
    if not base.is_dir():
        raise PlaybookLoadError(f"Playbooks directory not found: {directory}")

    paths = sorted(base.glob("*.yaml"))
    if not paths:
        raise PlaybookLoadError(f"No playbook YAML files found in {directory}")

    playbooks: dict[str, Playbook] = {}
    warnings: list[str] = []

    for path in paths:
        size = path.stat().st_size
        if size > MAX_PLAYBOOK_BYTES:
            raise PlaybookLoadError(
                f"{path.name}: exceeds max playbook size ({size} > {MAX_PLAYBOOK_BYTES} bytes)"
            )
        raw = path.read_text(encoding="utf-8")
        if _has_alias_or_anchor(raw):
            raise PlaybookLoadError(
                f"{path.name}: YAML aliases or anchors are not allowed"
            )
        try:
            data = yaml.safe_load(raw)
        except (yaml.YAMLError, RecursionError) as exc:
            raise PlaybookLoadError(f"{path.name}: failed to parse YAML: {exc}") from exc

        if not isinstance(data, dict):
            raise PlaybookLoadError(f"{path.name}: root must be a YAML mapping")

        try:
            pb = Playbook.model_validate(data)
        except Exception as exc:
            raise PlaybookLoadError(f"{path.name}: invalid playbook schema: {exc}") from exc

        if pb.class_id in playbooks:
            raise PlaybookLoadError(
                f"{path.name}: duplicate class_id {pb.class_id!r}"
            )

        for item in pb.evidence_checklist:
            if item.source not in _KNOWN_SOURCES:
                warnings.append(
                    f"{path.name}: unknown checklist source {item.source!r}"
                )
        playbooks[pb.class_id] = pb

    return playbooks, warnings
