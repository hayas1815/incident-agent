# Incident Report: auth_perm_dev

- **Is real incident**: `True`
- **Failure domain**: `authentication_permissions_or_connectivity`
- **Severity**: `high`
- **First affected component**: `orders_extractor`
- **Confidence**: `low` (0.00)
- **Approval gate**: `PENDING`

## Diagnosis
- **Symptom**: The orders_extractor job failed with an HTTP 403 Access Denied error on dataset orders_curated.
- **Root cause**: None (not verified)
- **Summary**: No root cause verified from available evidence.
- **Confidence rationale**: Base 0.15; +0.15 change or audit event found in plausible window before first failure; -0.15 1 ordering or timezone risk(s); -0.30 3 missing evidence item(s); capped at low: no verified root-cause claim; Final 0.00 (low)

## Verified Claims
- (none)

## Missing Evidence
- Evidence of the specific policy change or role removal that caused the access denial (E-007 shows a delta but not the full context of why it was removed).
- Evidence of credential rotation or expiration for the service account orders-ext@demo-proj.iam.gserviceaccount.com (E-009 mentions a hypothesis but provides no direct evidence).
- direct verified evidence establishing root cause

## Verification Notes
- Ordering risk: Overlapping time span (1 overlapping pairs; examples: E-009 inside E-006): ordering within that window is unresolved; a narrower line-level search is needed.

## Stage Timing (seconds)
- intake: 0.005s
- graph_timeline: 0.000s
- triage: 12.886s
- investigate: 7.310s
- diagnose: 8.268s
- total: 28.480s
- Investigation status: COMPLETE (no new evidence found during widening)
