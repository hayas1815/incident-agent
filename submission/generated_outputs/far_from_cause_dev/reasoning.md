# Incident Report: far_from_cause_dev

- **Is real incident**: `True`
- **Failure domain**: `sql_or_transformation_error`
- **Severity**: `high`
- **First affected component**: `ingest_sales`
- **Confidence**: `medium` (0.45)
- **Approval gate**: `PENDING`

## Initial abnormal signal
- **S-001** (alerts/01_alert.json, 2026-12-18T02:05:00+00:00): bi_export returned empty report

## Affected components
- **First affected component**: `ingest_sales`
- **Upstream chain**: raw_sales
- **Downstream blast radius**: stg_sales, fct_sales, bi_export

## Investigation activities
- **Tool calls**: 29 (files=27, git=2)
- **Model calls**: 10
- **Loops**: 1
- **Hypotheses**: 2 open / 3 closed (total 5)

## Diagnosis
- **Symptom**: bi_export returned empty report with zero rows processed.
- **Root cause**: ingest_sales failed; preceded by Commit b0c43f6d2e changed sql/ingest_sales.sql: removed -SELECT sale_id, store_id, total_amt, partition_date FROM raw_sales / added +SELECT sale_id, store_id,...
- **Summary**: A recent code change removed the partition_date column from the raw_sales projection, causing a downstream filter to match zero partitions and resulting in an empty export.
- **Confidence rationale**: Base 0.15; +0.15 1 verified claim(s) grounded in evidence; +0.15 change or audit event found in plausible window before first failure; +0.15 cause evidence precedes symptom evidence with non-overlapping spans; +0.15 2 competing hypothesis(es) refuted with evidence; -0.30 3 missing evidence item(s); Final 0.45 (medium)

## Verified Claims
- **C1** (E-008): Commit b0c43f6d2e changed sql/ingest_sales.sql: removed -SELECT sale_id, store_id, total_amt, partition_date FROM raw_sales / added +SELECT sale_id, store_id, total_amt FROM raw_sales | quote: "-SELECT sale_id, store_id, total_amt, partition_date FROM raw_sales
+SELECT sale_id, store_id, total_amt FROM raw_sales"

## Missing Evidence
- No data evidence found: source column samples for referenced expressions
- Graph warning: 5 unparseable SQL snippet(s) skipped (e.g. E-008, E-009, E-020)
- verified supporting quote for rejected claim(s)

## Verification Notes
- Removed claim `C2`
- Removed claim `C3`
- Removed claim `C4`
- Ordering risk: Overlapping time span (9 overlapping pairs; examples: E-004 inside E-011, E-004 inside E-015, E-010 inside E-004): ordering within that window is unresolved; a narrower line-level search is needed.

## Stage Timing (seconds)
- intake: 0.035s
- graph_timeline: 0.001s
- triage: 14.400s
- investigate: 87.894s
- diagnose: 16.330s
- total: 118.672s
- Investigation status: COMPLETE (max widening iterations (1) reached)
