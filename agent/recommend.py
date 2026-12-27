"""Deterministic Level 2 remediation recommendation builder.

Produces a proposed, evidence-grounded change package only; it never applies
changes and never executes shell, network, or mutating file operations.
"""

from __future__ import annotations

import re

from agent.playbooks import Playbook
from agent.schemas import Recommendation
from agent.verifier import VerificationReport
from agent.triage import TriageResult


def _clean_evidence_ids(items: tuple[str, ...] | list[str] | None) -> list[str]:
    return list(dict.fromkeys(e for e in (items or ()) if e.startswith("E-")))


def build_recommendation(
    triage: TriageResult,
    verification: VerificationReport,
    playbook: Playbook | None,
    *,
    evidence_ids: tuple[str, ...] | list[str] | None = None,
) -> Recommendation | None:
    """Build one conservative recommendation for a real incident with a verified root cause."""
    if not triage.is_real_incident:
        return None
    if triage.first_affected_component is None:
        return None
    if not verification.root_cause_verified:
        return None
    assessment = verification.causal_assessment
    if assessment is None:
        return None
    if (
        assessment.classification != "CONFIRMED_CAUSE"
        or not assessment.eligible_for_remediation
    ):
        return None

    refs = _clean_evidence_ids(evidence_ids)
    if not refs:
        refs = list(dict.fromkeys(
            eid
            for claim in verification.verified_claims
            for eid in claim.evidence_ids
        ))
    if not refs:
        return None

    component = triage.first_affected_component
    domain = triage.failure_domain
    # Prefer a concrete file/model alias from evidence references. The
    # recommender does not know incident IDs or expected incident strings.
    alias_candidates: list[str] = []
    for eid in refs:
        for claim in verification.verified_claims:
            if eid in claim.evidence_ids:
                alias_candidates.append(claim.quote or claim.statement)
    for alias in alias_candidates:
        low = alias.lower()
        for match in re.findall(r"\b[A-Za-z][A-Za-z0-9_.-]*(?:\.(?:sql|py|csv|yaml|json))\b", low):
            component = match
            break
        if component != triage.first_affected_component:
            break

    if domain in ("sql_or_transformation_error", "schema_or_data_contract_change"):
        action_type = "code" if "sql" in domain else "data_correction"
        proposed = (
            f"Restore the last verified expression/contract for {component}, "
            "or add an explicit guard, then deploy through a bounded review."
        )
        risks = [
            "Restoring an older expression can reintroduce another historical defect.",
            "Changing the contract can affect downstream consumers.",
        ]
        validation = (
            f"Run the failing {component} job on a bounded copy of the last known-good "
            "and failing input slices; compare rows, nulls, types, and downstream totals."
        )
        rollback = (
            f"Restore the exact prior {component} revision or contract and rerun the "
            "bounded validation slice before any broader rollout."
        )
    elif domain in (
        "authentication_permissions_or_connectivity",
        "auth_permissions_or_connectivity",
    ):
        action_type = "permission"
        proposed = (
            f"Restore the minimum required role or credential for {component} "
            "under change control; do not grant broader access."
        )
        risks = [
            "A broad role grant can increase privilege or violate least-privilege policy.",
            "Credential rotation can temporarily invalidate existing clients.",
        ]
        validation = (
            f"Verify the exact denied dataset/resource in a non-production run, confirm "
            "access succeeds, and review audit logs for the expected single identity."
        )
        rollback = (
            f"Disable or revoke only the newly proposed credential/role, restore the prior "
            "approved identity mapping, and recheck the workload."
        )
    elif domain in (
        "infrastructure_or_configuration_change",
        "gcp_service_degradation_or_misconfiguration",
    ):
        action_type = "config"
        proposed = (
            f"Revert or stage the limiting configuration change for {component} "
            "and retain a bounded increase only after review."
        )
        risks = [
            "Reverting configuration can change capacity or performance characteristics.",
            "A staged increase can overcommit shared infrastructure.",
        ]
        validation = (
            f"Apply the proposal only in a controlled window; verify {component} latency, "
            "queue depth, saturation, and successful reruns against baseline."
        )
        rollback = (
            f"Restore the exact prior configuration revision for {component} and confirm "
            "the known-good baseline before reopening traffic."
        )
    elif domain in ("data_pipeline_failure", "framework_or_application_code_defect"):
        action_type = "code"
        proposed = (
            f"Restore the prior aggregation/execution behavior for {component} or reduce "
            "memory/parallelism pressure through a staged code/config change."
        )
        risks = [
            "Restoring older code can undo unrelated fixes.",
            "Changing memory or parallelism can shift the bottleneck to another worker.",
        ]
        validation = (
            f"Replay a bounded input volume through {component}; compare throughput, "
            "worker memory, failures, and downstream output totals."
        )
        rollback = (
            f"Restore the prior {component} revision/resource setting and rerun the "
            "bounded replay before broader rollout."
        )
    elif domain == "api_failure_or_dependency_issue":
        action_type = "infrastructure"
        proposed = (
            f"Restore the previously healthy dependency route or staged retry/backoff "
            "policy for {component}."
        )
        risks = [
            "Route changes can move traffic to a degraded fallback.",
            "Retry changes can amplify downstream load.",
        ]
        validation = (
            f"Test the dependency endpoint and {component} in a bounded canary; verify "
            "success rate, latency, and retry volume."
        )
        rollback = (
            f"Restore the prior route/retry configuration and confirm traffic and dependency "
            "health return to baseline."
        )
    elif domain in ("data_quality_or_unexpected_source_data", "false_alarm"):
        action_type = "data_correction"
        proposed = (
            f"Correct or quarantine the source data slice affecting {component}, "
            "without rewriting unrelated records."
        )
        risks = [
            "Source correction may alter audit history or downstream totals.",
            "Quarantine may delay legitimate records if scope is too broad.",
        ]
        validation = (
            f"Validate the bounded source slice against data-quality rules and compare "
            "row counts, null rates, and downstream totals."
        )
        rollback = (
            f"Restore the original source slice and quarantine manifest for {component}; "
            "rerun the bounded validation."
        )
    else:
        action_type = "escalate"
        proposed = (
            f"Escalate the verified issue to the owner of {component}; gather the missing "
            "evidence before proposing a change."
        )
        risks = [
            "Premature remediation can affect an unrelated component.",
            "Missing evidence may leave the root cause unresolved.",
        ]
        validation = (
            f"Owner review of the evidence set, timeline, dependency path, and bounded "
            "validation plan before any implementation."
        )
        rollback = (
            f"No change should be applied until evidence is complete; if a change is "
            "proposed later, restore the exact prior state and rerun validation."
        )

    if playbook is not None:
        option = "; ".join(playbook.recommendation_options[:2])
        rationale = (
            f"The verified diagnosis links {component} to {domain}; the playbook "
            f"guideline is: {option}"
        )
    else:
        rationale = f"The verified diagnosis links {component} to {domain}."

    return Recommendation(
        id="R-001",
        action_type=action_type,
        target=component,
        proposed_change=proposed,
        rationale=rationale,
        risks=risks,
        impacted_components=[component],
        validation_plan=validation,
        rollback=rollback,
        evidence_ids=refs,
        status="PROPOSED_NOT_APPLIED",
    )
