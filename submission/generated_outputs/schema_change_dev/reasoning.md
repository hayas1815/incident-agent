# Incident Report: schema_change_dev

- **Is real incident**: `True`
- **Failure domain**: `schema_or_data_contract_change`
- **Severity**: `high`
- **First affected component**: `customers_bq_load`
- **Confidence**: `low` (0.30)
- **Approval gate**: `PENDING`

## Initial abnormal signal
- **S-001** (signal.json, 2026-12-18T07:20:00+00:00): BigQuery customers load job failed during nightly ingest

## Affected components
- **First affected component**: `customers_bq_load`
- **Dependency graph**: not available in evidence

## Investigation activities
- **Tool calls**: 31 (files=28, git=3)
- **Model calls**: 4
- **Loops**: 1
- **Hypotheses**: 1 open / 1 closed (total 2)

## Diagnosis
- **Symptom**: BigQuery customers_bq_load job failed with error 'Field customer_id not found in source file'
- **Root cause**: customers_bq_load (customers_extract.csv [bytes 0..56] [rows 1-2]) root cause: cust_id,region,segment; Field customer_id not found in source file"
- **Summary**: Nightly BigQuery load for customers table failed due to missing required field 'customer_id' in incoming source data
- **Confidence rationale**: Base 0.15; +0.15 6 verified claim(s) grounded in evidence; +0.15 change or audit event found in plausible window before first failure; +0.15 independent evidence kinds corroborate claims (config, csv_rows, git_commit, json_record, log_search_excerpt); -0.30 3 missing evidence item(s); Final 0.30 (low)

## Verified Claims
- **C1** (E-006): An upstream producer renamed, dropped, or retyped a field consumed by customers_bq_load (E-006): "Field customer_id not found in source file" | quote: ""Field customer_id not found in source file""
- **C2** (E-009): Commit 2e38c5ea25 changed configs/retries.yaml: removed -max_retries: 2 / added +max_retries: 3 | quote: "-max_retries: 2
+max_retries: 3"
- **C3** (E-004): Config/data evidence csv_rows (E-004): cust_id,region,segment | quote: "cust_id,region,segment"
- **C4** (E-001): Config evidence config (E-001): max_retries: 3 | quote: "max_retries: 3"
- **C5** (E-011): Symptom log_search_excerpt evidence (E-011): 3 "message": "Field customer_id not found in source file", | quote: "3 "message": "Field customer_id not found in source file","
- **C6** (E-008): Supporting json_record evidence (E-008): "state": "failed", "task": "customers_bq_load" } | quote: ""state": "failed", "task": "customers_bq_load" }"

## Missing Evidence
- No logs evidence found: Check load or validator output for column mismatch details
- No lineage evidence found: Identify the upstream producer feeding the failing loader
- No audit or IAM log evidence found: check administrative, permission, or policy changes before the anomaly

## Verification Notes

## Stage Timing (seconds)
- intake: 0.025s
- graph_timeline: 0.001s
- triage: 10.575s
- investigate: 11.300s
- diagnose: 7.224s
- total: 29.135s
- Investigation status: COMPLETE (max widening iterations (1) reached)
