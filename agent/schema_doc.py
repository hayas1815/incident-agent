"""Generate docs/OUTPUT_SCHEMA.md and docs/package.schema.json from Package (Step 12).

Usage:
    python -m agent.schema_doc
"""

from __future__ import annotations

import json
from pathlib import Path

from agent.schemas import Package

_FIELD_DESCRIPTIONS: dict[str, str] = {
    "schema_version": "Semantic version string for the Package schema.",
    "incident": "Incident classification, severity, signals, and first affected component.",
    "investigation": "Hypotheses, retrieved masked evidence, causal links, timeline, dependency trace, and loops.",
    "diagnosis": "Symptom, verified root cause (or null), summary, grounded claims, confidence, and missing evidence.",
    "security": "Prompt-injection flags and total masked secret/PII replacements.",
    "recommendation": "Level 2 recommendation for verified real incidents (status must be PROPOSED_NOT_APPLIED); null for false alarms and weak evidence.",
    "approval_gate": "Human approval gate (always PENDING with empty reviewer fields in Package).",
    "usage": "Model metadata, prompt hashes, seed, config, token counts, tool calls, and wall-clock time.",
}

_VALIDATOR_NOTES: tuple[str, ...] = (
    "All models forbid extra/unknown fields (`extra=\"forbid\"`).",
    "All datetimes must be timezone-aware and are normalized to UTC.",
    "`Package.approval_gate.decision` must be `PENDING`; `reviewer`, `decided_at`, and `notes` must be `None`.",
    "All `investigation.evidence` IDs must be unique.",
    "Every evidence ID cited by `claims`, `causal_links`, `hypotheses`, `timeline`, and `recommendation` must exist in `investigation.evidence`.",
    "Every `security.injection_flags[].evidence_id` must exist in `investigation.evidence` or `incident.signals`.",
    "When `diagnosis.root_cause` is not `None`, `diagnosis.claims` must be non-empty.",
    "When `recommendation` is not `None`, `diagnosis.root_cause` must not be `None`.",
    "When `diagnosis.confidence.level` is `high`, `diagnosis.missing_evidence` must be empty.",
    "When `incident.is_real_incident` is `False`, both `diagnosis.root_cause` and `recommendation` must be `None`.",
    "A `Hypothesis` with status `supported` requires `supporting_evidence_ids`; status `rejected` requires `refuting_evidence_ids`.",
    "`Claim` and `CausalLink` require a non-empty `evidence_ids` list.",
    "`Recommendation.status` can only be `PROPOSED_NOT_APPLIED` and requires non-empty `risks`, `validation_plan`, `rollback`, and `evidence_ids`.",
)


def _format_type(prop: dict[str, object]) -> str:
    if "$ref" in prop:
        return str(prop["$ref"]).rsplit("/", 1)[-1]
    if "anyOf" in prop and isinstance(prop["anyOf"], list):
        return " | ".join(_format_type(item) for item in prop["anyOf"] if isinstance(item, dict))
    t = prop.get("type")
    if t == "array":
        items = prop.get("items")
        inner = _format_type(items) if isinstance(items, dict) else "any"
        return f"list[{inner}]"
    if "const" in prop:
        return f"const({prop['const']!r})"
    if "enum" in prop and isinstance(prop["enum"], list):
        return " | ".join(repr(x) for x in prop["enum"])
    return str(t or "any")


def render_schema_json() -> str:
    """Return canonical deterministic JSON Schema for ``Package``."""
    return json.dumps(Package.model_json_schema(), indent=2, sort_keys=True) + "\n"


def render_schema_markdown() -> str:
    """Return human-readable Markdown documentation for ``Package``."""
    schema = Package.model_json_schema()
    props = schema.get("properties", {})
    required = set(schema.get("required", ()))

    lines = [
        "# Output Schema (`Package`)",
        "",
        "Generated automatically from `agent.schemas.Package` via `python -m agent.schema_doc`.",
        "Do not edit by hand; rerun the command after schema changes.",
        "",
        "## Top-Level Fields",
        "",
        "| Field | Type | Required | Description |",
        "|---|---|---|---|",
    ]
    for name in props:
        ftype = _format_type(props[name])
        req = "yes" if name in required else "no"
        desc = _FIELD_DESCRIPTIONS.get(name, "")
        lines.append(f"| `{name}` | `{ftype}` | {req} | {desc} |")

    lines.extend(["", "## Nested Models", ""])
    defs = schema.get("$defs", {})
    for model_name in sorted(defs):
        mdef = defs[model_name]
        mprops = mdef.get("properties", {})
        mreq = set(mdef.get("required", ()))
        lines.append(f"### `{model_name}`")
        lines.append("")
        lines.append("| Field | Type | Required |")
        lines.append("|---|---|---|")
        for fname in mprops:
            lines.append(f"| `{fname}` | `{_format_type(mprops[fname])}` | {'yes' if fname in mreq else 'no'} |")
        lines.append("")

    lines.extend(["## Validators & Invariants", ""])
    for note in _VALIDATOR_NOTES:
        lines.append(f"- {note}")
    lines.append("")
    return "\n".join(lines)


def write_schema_docs(docs_dir: Path = Path("docs")) -> tuple[Path, Path]:
    docs_dir.mkdir(parents=True, exist_ok=True)
    json_path = docs_dir / "package.schema.json"
    md_path = docs_dir / "OUTPUT_SCHEMA.md"
    json_path.write_text(render_schema_json(), encoding="utf-8")
    md_path.write_text(render_schema_markdown(), encoding="utf-8")
    return json_path, md_path


def main() -> int:
    jp, mp = write_schema_docs()
    print(f"Wrote {jp} and {mp}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
