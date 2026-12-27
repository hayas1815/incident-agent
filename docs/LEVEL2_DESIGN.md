# Level 2 — Remediation Recommendation and Human Approval

## Scope

Level 2 starts only after a real incident has a verified root-cause diagnosis whose
deterministic `CausalAssessment` is `CONFIRMED_CAUSE` (`eligible_for_remediation =
true`). It produces a `Recommendation` for human review; it does not execute, patch,
rotate, revert, configure, or deploy anything.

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

Review decisions are written separately from the package:

- `approval_log.jsonl` is an append-only hash-chained log. Each record includes
  `package_sha256` (exact package bytes), `sequence`, `previous_hash`, `record_hash`,
  reviewer, decision, notes, and timestamp.
- `approval.json` mirrors the latest verified record for convenience.
- `verify_approval_record()` reports `verified`, `tampered`, `unverified_legacy`,
  or `missing`; writes use a file lock and reject appending to a tampered chain or
  package-byte mismatch with `ApprovalIntegrityError`.

A review decision never mutates incident evidence, source code, data,
infrastructure, or configuration, and never changes the package's PENDING gate.

## Interfaces

- CLI: `python -m agent.level2_cli explain <package.json>`
- CLI review: `python -m agent.level2_cli review <package.json> approve|reject|request_more_investigation --reviewer <name>`
- Browser UI: `python -m agent.level2_server`, then open `http://127.0.0.1:8787`

## Browser Security

- The local server binds `127.0.0.1` and validates the `Host` header against
  loopback host/port allowlists.
- `GET /` and `POST /review` require a same-origin `Origin` or `Referer`; otherwise
  the request is rejected with `403`.
- Review forms embed a per-process random CSRF token checked in constant time;
  missing or invalid tokens return `403` before any write.
- Request bodies above 64 KiB return `400`; package IDs/`package.json` paths are
  resolved strictly under the review output directory.
- Responses send CSP, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`,
  `Referrer-Policy: no-referrer`, and `Cache-Control: no-store`.

## Safety

- Only real incidents with verified root-cause claims classified as
  `CONFIRMED_CAUSE` receive recommendations. `PROBABLE_CAUSE`,
  `CONTRIBUTING_FACTOR`, `INSUFFICIENT_EVIDENCE`, `REJECTED_HYPOTHESIS`, false
  alarms, and weak evidence receive no recommendation.
- Package validation rejects a recommendation when the causal assessment is
  present and not `CONFIRMED_CAUSE`/eligible.
- Recommendation evidence IDs are checked against the package evidence ledger.
- The UI and CLI contain no apply/change endpoint or mutation command.
- The read-only broker continues to enforce source boundaries.
- Legacy standalone approval records without hashes remain readable but are
  displayed as `UNVERIFIED_LEGACY`; tampered records are displayed as `TAMPERED`.

See `docs/OPERATIONS.md` for failure handling and recovery.
