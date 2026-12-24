# Incident Report: large_log_sql_held

- **Is real incident**: `True`
- **Failure domain**: `other:undetermined`
- **Severity**: `unknown`
- **First affected component**: `unknown`
- **Confidence**: `low` (0.15)
- **Approval gate**: `PENDING`

## Initial abnormal signal
- **S-001** (data-quality-watch, 2026-12-21T06:48:00+00:00): Nightly invoice rollup job aborted during warehouse transform

## Affected components
- **First affected component**: `not available in evidence`
- **Dependency graph**: not available in evidence

## Investigation activities
- **Tool calls**: 31 (files=29, git=2)
- **Model calls**: 4
- **Loops**: 1
- **Hypotheses**: 1 open / 1 closed (total 2)

## Diagnosis
- **Symptom**: Nightly invoice rollup job aborted during warehouse transform
- **Root cause**: affected component failed; preceded by Commit 6d8a54d5ac changed models/invoice_rollup.sql: removed -SELECT invoice_id, net_amount / NULLIF(unit_count, 0) AS unit_price / added +SELECT invoice_id,...
- **Summary**: A recent code change removed NULLIF protection for unit_count division, causing the nightly rollup job to fail due to a zero-division error on records with zero units.
- **Confidence rationale**: Base 0.15; +0.15 1 verified claim(s) grounded in evidence; +0.15 change or audit event found in plausible window before first failure; +0.15 cause evidence precedes symptom evidence with non-overlapping spans; -0.30 4 missing evidence item(s); -0.15 triage fell back to undetermined; capped at low: triage fallback; Final 0.15 (low)

## Verified Claims
- **C1** (E-030): Commit 6d8a54d5ac changed models/invoice_rollup.sql: removed -SELECT invoice_id, net_amount / NULLIF(unit_count, 0) AS unit_price / added +SELECT invoice_id, net_amount / unit_count AS unit_price | quote: "-SELECT invoice_id, net_amount / NULLIF(unit_count, 0) AS unit_price
+SELECT invoice_id, net_amount / unit_count AS unit_price"

## Missing Evidence
- No audit evidence found: Check administrative or access changes before the anomaly
- Truncated or deferred file (partially read: use search): logs/warehouse_job.log
- Graph warning: 5 unparseable SQL snippet(s) skipped (e.g. E-030, E-031, E-034)
- verified supporting quote for rejected claim(s)

## Verification Notes
- Removed claim `C2`
- Removed claim `C3`
- Ordering risk: Overlapping time span (20 overlapping pairs; examples: E-010 inside E-009, E-011 inside E-010, E-012 inside E-011): ordering within that window is unresolved; a narrower line-level search is needed.

## Stage Timing (seconds)
- intake: 0.113s
- graph_timeline: 0.006s
- triage: 41.448s
- investigate: 44.886s
- diagnose: 8.677s
- total: 95.148s
- Investigation status: COMPLETE (max widening iterations (1) reached)
