"""Human approval workflow with a tamper-evident, package-bound hash chain.

The live pipeline always writes PENDING packages. This module creates a separate,
review-only decision record; it never changes incident evidence or applies changes.
Each decision is appended to ``approval_log.jsonl`` and bound to the exact
``package.json`` bytes by SHA-256. The latest verified decision is mirrored in
``approval.json`` for convenience.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

_DECISIONS = frozenset({"approve", "reject", "request_more_investigation"})
GENESIS_HASH = "0" * 64
LOG_FILENAME = "approval_log.jsonl"


class ApprovalIntegrityError(ValueError):
    """Raised when an existing approval chain or package binding is invalid."""


def canonical_json(payload: Any) -> str:
    """Return canonical UTF-8 JSON used for deterministic hashing."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(data: bytes | str) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def compute_package_sha256(package_path: Path) -> str:
    """Hash the exact stored package bytes so any edit is detectable."""
    return sha256_hex(package_path.read_bytes())


class ApprovalDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    package_id: str
    decision: str
    reviewer: str
    notes: str
    decided_at: str
    recommendation_id: str | None = None
    status: str = "PROPOSED_NOT_APPLIED"
    record_version: str = "1"
    package_sha256: str = ""
    sequence: int = 1
    previous_hash: str = GENESIS_HASH
    record_hash: str = ""

    def payload_without_hash(self) -> dict[str, Any]:
        data = self.model_dump(mode="json")
        data.pop("record_hash", None)
        return data

    def compute_hash(self) -> str:
        return sha256_hex(canonical_json(self.payload_without_hash()))


class ApprovalVerification(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    status: Literal["verified", "tampered", "unverified_legacy", "missing"]
    reason: str
    record: dict[str, Any] | None = None
    sequence: int | None = None


def _read_log(log_path: Path) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    try:
        text = log_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ApprovalIntegrityError(f"cannot read approval log: {exc}") from exc
    for line_no, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ApprovalIntegrityError(
                f"approval log line {line_no} is not valid JSON"
            ) from exc
        if not isinstance(item, dict):
            raise ApprovalIntegrityError(
                f"approval log line {line_no} is not an object"
            )
        entries.append(item)
    return entries


def _validate_chain(
    entries: list[dict[str, Any]],
    *,
    package_id: str,
    package_sha256: str,
) -> list[ApprovalDecision]:
    if not entries:
        raise ApprovalIntegrityError("approval log is empty")
    validated: list[ApprovalDecision] = []
    previous = GENESIS_HASH
    for expected_seq, raw in enumerate(entries, start=1):
        try:
            decision = ApprovalDecision.model_validate(raw)
        except Exception as exc:
            raise ApprovalIntegrityError(
                f"approval log entry {expected_seq} is invalid"
            ) from exc
        if decision.sequence != expected_seq:
            raise ApprovalIntegrityError(
                f"approval log sequence gap at entry {expected_seq}"
            )
        if decision.previous_hash != previous:
            raise ApprovalIntegrityError(
                f"approval log hash chain break at sequence {expected_seq}"
            )
        if decision.record_hash != decision.compute_hash():
            raise ApprovalIntegrityError(
                f"approval log record hash mismatch at sequence {expected_seq}"
            )
        if decision.package_id != package_id:
            raise ApprovalIntegrityError(
                f"approval record sequence {decision.sequence} belongs to another package"
            )
        if decision.package_sha256 != package_sha256:
            raise ApprovalIntegrityError(
                f"approval record sequence {decision.sequence} does not match package bytes"
            )
        previous = decision.record_hash
        validated.append(decision)
    return validated


def verify_approval_record(package_path: str | Path) -> ApprovalVerification:
    """Verify package binding, hash-chain continuity, and the latest mirrored record."""
    path = Path(package_path).resolve(strict=True)
    if path.name != "package.json":
        raise ValueError("package_path must point to package.json")
    log_path = path.with_name(LOG_FILENAME)
    approval_path = path.with_name("approval.json")

    if not approval_path.is_file() and not log_path.is_file():
        return ApprovalVerification(
            status="missing", reason="no approval record written yet"
        )

    try:
        package_data = json.loads(path.read_text(encoding="utf-8"))
        package_id = str(
            (package_data.get("incident") or {}).get("id", path.parent.name)
        )
        package_sha256 = compute_package_sha256(path)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        return ApprovalVerification(
            status="tampered", reason=f"package.json is unreadable: {exc}"
        )

    if not log_path.is_file():
        # Legacy standalone approval.json (pre-Pass 3) is readable but unverified.
        try:
            raw = json.loads(approval_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("approval record is not an object")
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            return ApprovalVerification(
                status="tampered", reason=f"approval.json is unreadable: {exc}"
            )
        if raw.get("record_hash"):
            return ApprovalVerification(
                status="tampered",
                reason="hash-chained approval record has no approval log",
                record=raw,
            )
        return ApprovalVerification(
            status="unverified_legacy",
            reason="legacy approval.json has no package binding or hash chain",
            record=raw,
        )

    try:
        entries = _read_log(log_path)
        validated = _validate_chain(
            entries, package_id=package_id, package_sha256=package_sha256
        )
    except ApprovalIntegrityError as exc:
        return ApprovalVerification(status="tampered", reason=str(exc))

    latest = validated[-1]
    if not approval_path.is_file():
        return ApprovalVerification(
            status="tampered",
            reason="approval.json is missing while approval log exists",
            record=latest.model_dump(mode="json"),
            sequence=latest.sequence,
        )
    try:
        mirrored_raw = json.loads(approval_path.read_text(encoding="utf-8"))
        mirrored = ApprovalDecision.model_validate(mirrored_raw)
    except Exception as exc:
        return ApprovalVerification(
            status="tampered",
            reason=f"approval.json is invalid or unreadable: {exc}",
            record=latest.model_dump(mode="json"),
            sequence=latest.sequence,
        )
    if mirrored.model_dump(mode="json") != latest.model_dump(mode="json"):
        return ApprovalVerification(
            status="tampered",
            reason="approval.json does not match the latest hash-chained record",
            record=latest.model_dump(mode="json"),
            sequence=latest.sequence,
        )
    return ApprovalVerification(
        status="verified",
        reason="package hash binding and approval hash chain verified",
        record=latest.model_dump(mode="json"),
        sequence=latest.sequence,
    )


def apply_review(
    package_path: str | Path,
    *,
    decision: str,
    reviewer: str,
    notes: str = "",
) -> ApprovalDecision:
    """Validate a human decision and append a tamper-evident separate record."""
    if decision not in _DECISIONS:
        raise ValueError(f"decision must be one of {sorted(_DECISIONS)}")
    reviewer = reviewer.strip()
    if not reviewer:
        raise ValueError("reviewer is required")

    path = Path(package_path).resolve(strict=True)
    if path.name != "package.json":
        raise ValueError("package_path must point to package.json")
    raw_bytes = path.read_bytes()
    package_sha256 = sha256_hex(raw_bytes)
    data = json.loads(raw_bytes.decode("utf-8"))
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

    package_id = str(data.get("incident", {}).get("id", path.parent.name))
    rec_id = recommendation.get("id")
    log_path = path.with_name(LOG_FILENAME)
    approval_path = path.with_name("approval.json")
    lock_path = path.with_name(".approval.lock")

    with lock_path.open("a+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            existing_entries: list[dict[str, Any]] = []
            if log_path.is_file():
                existing_entries = _read_log(log_path)
                validated = _validate_chain(
                    existing_entries,
                    package_id=package_id,
                    package_sha256=package_sha256,
                )
                if not approval_path.is_file():
                    raise ApprovalIntegrityError(
                        "approval.json is missing while approval log exists"
                    )
                try:
                    mirrored = ApprovalDecision.model_validate(
                        json.loads(approval_path.read_text(encoding="utf-8"))
                    )
                except Exception as exc:
                    raise ApprovalIntegrityError(
                        f"approval.json is invalid: {exc}"
                    ) from exc
                if mirrored.model_dump(mode="json") != validated[-1].model_dump(mode="json"):
                    raise ApprovalIntegrityError(
                        "approval.json does not match the latest hash-chained record"
                    )
                previous_hash = validated[-1].record_hash
                sequence = validated[-1].sequence + 1
            else:
                # Legacy standalone record is allowed to start a new chain only
                # if it has no hash claim; never overwrite a broken hash record.
                if approval_path.is_file():
                    try:
                        legacy = json.loads(approval_path.read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError) as exc:
                        raise ApprovalIntegrityError(
                            f"existing approval.json is unreadable: {exc}"
                        ) from exc
                    if isinstance(legacy, dict) and legacy.get("record_hash"):
                        raise ApprovalIntegrityError(
                            "existing approval.json claims a hash but has no approval log"
                        )
                previous_hash = GENESIS_HASH
                sequence = 1

            now = datetime.now(timezone.utc).isoformat()
            provisional = ApprovalDecision(
                package_id=package_id,
                decision=decision,
                reviewer=reviewer,
                notes=notes.strip(),
                decided_at=now,
                recommendation_id=rec_id,
                status="PROPOSED_NOT_APPLIED",
                record_version="1",
                package_sha256=package_sha256,
                sequence=sequence,
                previous_hash=previous_hash,
                record_hash="",
            )
            record = provisional.model_copy(
                update={"record_hash": provisional.compute_hash()}
            )
            existing_entries.append(record.model_dump(mode="json"))

            log_tmp = path.with_name(f".approval_log.{now.replace(':', '').replace('+', '_')}.tmp")
            log_tmp.write_text(
                "\n".join(canonical_json(item) for item in existing_entries) + "\n",
                encoding="utf-8",
            )
            log_tmp.replace(log_path)

            tmp = path.with_name(
                f".approval.{now.replace(':', '').replace('+', '_')}.tmp"
            )
            tmp.write_text(record.model_dump_json(indent=2) + "\n", encoding="utf-8")
            tmp.replace(approval_path)
            return record
        finally:
            try:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
