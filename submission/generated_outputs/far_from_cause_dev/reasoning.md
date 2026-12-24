# Incident Report: far_from_cause_dev

- **Is real incident**: `True`
- **Failure domain**: `sql_or_transformation_error`
- **Severity**: `high`
- **First affected component**: `ingest_sales`
- **Confidence**: `low` (0.00)
- **Approval gate**: `PENDING`

## Diagnosis
- **Symptom**: bi_export returned empty report
- **Root cause**: None (not verified)
- **Summary**: No root cause verified from available evidence.
- **Confidence rationale**: Base 0.15; +0.15 change or audit event found in plausible window before first failure; +0.15 2 competing hypothesis(es) refuted with evidence; -0.15 1 ordering or timezone risk(s); -0.30 4 missing evidence item(s); capped at low: no verified root-cause claim; Final 0.00 (low)

## Verified Claims
- (none)

## Missing Evidence
- Missing data: Check source columns for edge-case values referenced by the failing expression
- verification of partition filter logic in ingest_sales
- confirmation that fct_sales intermediate shuffle spill was caused by data loss rather than resource constraints
- direct verified evidence establishing root cause

## Verification Notes
- Ordering risk: Overlapping time span (9 overlapping pairs; examples: E-004 inside E-011, E-004 inside E-015, E-010 inside E-004): ordering within that window is unresolved; a narrower line-level search is needed.

## Stage Timing (seconds)
- intake: 0.030s
- graph_timeline: 0.001s
- triage: 10.522s
- investigate: 30.466s
- diagnose: 5.780s
- total: 46.809s
- Investigation status: COMPLETE (max widening iterations (1) reached)
