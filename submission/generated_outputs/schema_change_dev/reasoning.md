# Incident Report: schema_change_dev

- **Is real incident**: `True`
- **Failure domain**: `schema_or_data_contract_change`
- **Severity**: `high`
- **First affected component**: `customers_bq_load`
- **Confidence**: `medium` (0.60)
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
- **Hypotheses**: 0 open / 2 closed (total 2)

## Diagnosis
- **Symptom**: BigQuery customers load job failed with error 'Field customer_id not found in source file'
- **Root cause**: customers_bq_load (retries.yaml) root cause: -max_retries: 2 / +max_retries: 3 (removed/omitted); cust_id,region,segment
- **Summary**: Nightly BigQuery customers load job failed due to missing customer_id field in source data; no verified root cause identified.
- **Confidence rationale**: Base 0.15; +0.15 6 verified claim(s) grounded in evidence; +0.15 change or audit event found in plausible window before first failure; +0.15 cause evidence precedes symptom evidence with non-overlapping spans; +0.15 2 competing hypothesis(es) refuted with evidence; +0.15 independent evidence kinds corroborate claims (config, csv_rows, git_commit, json_record, log_search_excerpt); -0.30 3 missing evidence item(s); Final 0.60 (medium)

## Verified Claims
- **C1** (E-009): Commit 2e38c5ea25 changed configs/retries.yaml: removed -max_retries: 2 / added +max_retries: 3 | quote: "-max_retries: 2
+max_retries: 3"
- **C2** (E-004): Config/data evidence csv_rows (E-004): cust_id,region,segment | quote: "cust_id,region,segment"
- **C3** (E-001): Config evidence config (E-001): max_retries: 3 | quote: "max_retries: 3"
- **C4** (E-011): Symptom log_search_excerpt evidence (E-011): 2> "component": "customers_bq_load", 3 "message": "Field customer_id not found in source file", 4 "severity": "ERROR", | quote: "2> "component": "customers_bq_load", 3 "message": "Field customer_id not found in source file", 4 "severity": "ERROR","
- **C5** (E-005): Supporting json_record evidence (E-005): "description": "BigQuery customers load job failed during nightly ingest", "name": "MON-852", "severity": "high", "time": "2026-12-18T07:20:00Z" } | quote: ""description": "BigQuery customers load job failed during nightly ingest", "name": "MON-852", "severity": "high", "time": "2026-12-18T07:20:00Z" }"
- **C6** (E-006): Symptom json_record evidence (E-006): "component": "customers_bq_load", "message": "Field customer_id not found in source file", "severity": "ERROR", "timestamp": "2026-12-18T07:18:04Z" } | quote: ""component": "customers_bq_load", "message": "Field customer_id not found in source file", "severity": "ERROR", "timestamp": "2026-12-18T07:18:04Z" }"

## Missing Evidence
- No logs evidence found: Capture exact validation rule failures and affected row counts
- No lineage evidence found: Trace the source feed back to its origin system
- No audit or IAM log evidence found: check administrative, permission, or policy changes before the anomaly

## Verification Notes

## Stage Timing (seconds)
- intake: 0.029s
- graph_timeline: 0.001s
- triage: 6.915s
- investigate: 13.125s
- diagnose: 2.928s
- total: 23.008s
- Investigation status: COMPLETE (max widening iterations (1) reached)
