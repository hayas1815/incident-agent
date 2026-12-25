# Level 2 — Remediation Recommendation and Human Approval

## Scope

Level 2 starts only after a real incident has a verified root-cause diagnosis. It
produces a `Recommendation` for human review; it does not execute, patch, rotate,
revert, configure, or deploy anything.

## Recommendation Contents

Every recommendation includes:

- `target`: affected component
- `action_type`: code, config, infrastructure, permission, data correction, wait, escalation, or other
- `proposed_change`: bounded, non-applied proposal
- `rationale`: playbook-guided explanation linked to verified diagnosis
- `risks`: explicit operational risks
- `impacted_components`: components that may be affected
- `validation_plan`: bounded test or canary checks
- `rollback`: exact restoration and revalidation approach
- `evidence_ids`: verified evidence references
- `status`: `PROPOSED_NOT_APPLIED`

## Human Approval Gate

The pipeline package always writes:

- `approval_gate.decision = "PENDING"`
- `recommendation.status = "PROPOSED_NOT_APPLIED"`
- no reviewer, decision timestamp, or notes inside the generated package

Review decisions are written as a separate `approval.json` record. A decision does
not mutate incident evidence, source code, data, infrastructure, or configuration.

## Interfaces

- CLI: `python -m agent.level2_cli explain <package.json>`
- CLI review: `python -m agent.level2_cli review <package.json> approve|reject|request_more_investigation --reviewer <name>`
- Browser UI: `python -m agent.level2_server`, then open `http://127.0.0.1:8787`

## Safety

- Only real incidents with verified root-cause claims receive recommendations.
- False alarms and weak evidence receive no recommendation.
- Recommendation evidence IDs are checked against the package evidence ledger.
- The UI and CLI contain no apply/change endpoint or mutation command.
- The read-only broker continues to enforce source boundaries.
