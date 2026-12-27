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
- **Upstream chain**: raw_sales, fct_sales, stg_sales, ingest_sales
- **Downstream blast radius**: stg_sales, fct_sales, bi_export

## Investigation activities
- **Tool calls**: 29 (files=27, git=2)
- **Model calls**: 10
- **Loops**: 1
- **Hypotheses**: 4 open / 1 closed (total 5)

## Diagnosis
- **Symptom**: bi_export returned empty report with 0 rows processed
- **Root cause**: ingest_sales (ingest_sales.sql) root cause: -SELECT sale_id, store_id, total_amt, partition_date FROM raw_sales / +SELECT sale_id, store_id, total_amt FROM raw_sales (removed/omitted); partition filter matched 0 partitions
- **Summary**: A recent code change removed the partition_date column from the raw_sales projection, causing the ingest_sales partition filter to match zero partitions and result in an empty downstream export.
- **Confidence rationale**: Base 0.15; +0.15 5 verified claim(s) grounded in evidence; +0.15 change or audit event found in plausible window before first failure; +0.15 cause evidence precedes symptom evidence with non-overlapping spans; +0.15 independent evidence kinds corroborate claims (git_commit, log_chunk, log_search_excerpt, text_chunk); -0.30 4 missing evidence item(s); Final 0.45 (medium)

## Verified Claims
- **C1** (E-008): Commit b0c43f6d2e changed sql/ingest_sales.sql: removed -SELECT sale_id, store_id, total_amt, partition_date FROM raw_sales / added +SELECT sale_id, store_id, total_amt FROM raw_sales | quote: "-SELECT sale_id, store_id, total_amt, partition_date FROM raw_sales
+SELECT sale_id, store_id, total_amt FROM raw_sales"
- **C2** (E-004): Symptom log_chunk evidence (E-004): 2026-12-18T01:40:00Z WARN ingest_sales partition filter matched 0 partitions | quote: "2026-12-18T01:40:00Z WARN ingest_sales partition filter matched 0 partitions"
- **C4** (E-011): Symptom log_search_excerpt evidence (E-011): 1 2026-12-18T01:40:00Z WARN ingest_sales partition filter matched 0 partitions | quote: "1 2026-12-18T01:40:00Z WARN ingest_sales partition filter matched 0 partitions"
- **C5** (E-015): Symptom log_search_excerpt evidence (E-015): 1 2026-12-18T01:40:00Z WARN ingest_sales partition filter matched 0 partitions | quote: "1 2026-12-18T01:40:00Z WARN ingest_sales partition filter matched 0 partitions"
- **C6** (E-002): Corroborating text_chunk evidence (E-002): SELECT sale_id, store_id, total_amt FROM raw_sales | quote: "SELECT sale_id, store_id, total_amt FROM raw_sales"

## Missing Evidence
- No data evidence found: source column samples for referenced expressions
- Graph warning: 5 unparseable SQL snippet(s) skipped (e.g. E-008, E-009, E-020)
- verified supporting quote for rejected claim(s)
- No audit or IAM log evidence found: check administrative, permission, or policy changes before the anomaly

## Verification Notes
- Removed claim `C3`

## Stage Timing (seconds)
- intake: 0.031s
- graph_timeline: 0.001s
- triage: 10.485s
- investigate: 52.862s
- diagnose: 4.509s
- total: 67.899s
- Investigation status: COMPLETE (max widening iterations (1) reached)
