"""Human approval workflow for reviewed Level 2 packages.

The live pipeline always writes PENDING packages. This module creates a separate,
review-only decision record; it never changes incident evidence or applies changes.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

_DECISIONS = frozenset({"approve", "reject", "request_more_investigation"})


class ApprovalDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    package_id: str
    decision: str
    reviewer: str
    notes: str
    decided_at: str
    recommendation_id: str | None = None
    status: str = "PROPOSED_NOT_APPLIED"


def apply_review(
    package_path: str | Path,
    *,
    decision: str,
    reviewer: str,
    notes: str = "",
) -> ApprovalDecision:
    """Validate a human decision and write a separate `.approval.json` record."""
    if decision not in _DECISIONS:
        raise ValueError(f"decision must be one of {sorted(_DECISIONS)}")
    reviewer = reviewer.strip()
    if not reviewer:
        raise ValueError("reviewer is required")

    path = Path(package_path).resolve(strict=True)
    if path.name != "package.json":
        raise ValueError("package_path must point to package.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    recommendation = data.get("recommendation")
    gate = data.get("approval_gate") or {}
    if gate.get("decision") != "PENDING":
        raise ValueError("package approval gate is not PENDING")
    if (
        not isinstance(recommendation, dict)
        or recommendation.get("status") != "PROPOSED_NOT_APPLIED"
    ):
        raise ValueError(
            "package has no PROPOSED_NOT_APPLIED recommendation to review"
        )

    rec_id = recommendation.get("id")
    now = datetime.now(timezone.utc).isoformat()
    record = ApprovalDecision(
        package_id=str(data.get("incident", {}).get("id", path.parent.name)),
        decision=decision,
        reviewer=reviewer,
        notes=notes.strip(),
        decided_at=now,
        recommendation_id=rec_id,
        status="PROPOSED_NOT_APPLIED",
    )

    out = path.with_name("approval.json")
    tmp = path.with_name(f".approval.{now.replace(':', '').replace('+', '_')}.tmp")
    tmp.write_text(record.model_dump_json(indent=2) + "\n", encoding="utf-8")
    tmp.replace(out)
    return record
