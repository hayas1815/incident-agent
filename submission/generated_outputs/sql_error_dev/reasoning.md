# Incident Report: sql_error_dev

- **Is real incident**: `True`
- **Failure domain**: `sql_or_transformation_error`
- **Severity**: `high`
- **First affected component**: `stg_orders_sql`
- **Confidence**: `low` (0.15)
- **Approval gate**: `PENDING`

## Initial abnormal signal
- **S-001** (composer-monitoring, 2026-12-18T06:20:00+00:00): Revenue mart daily export produced zero rows

## Affected components
- **First affected component**: `stg_orders_sql`
- **Upstream chain**: raw_orders_csv
- **Downstream blast radius**: fct_revenue_mart, bi_export_task

## Investigation activities
- **Tool calls**: 42 (files=39, git=3)
- **Model calls**: 8
- **Loops**: 1
- **Hypotheses**: 3 open / 1 closed (total 4)

## Diagnosis
- **Symptom**: Revenue mart daily export produced zero rows with task failure
- **Root cause**: stg_orders_sql (stg_orders.sql) root cause: -JOIN dim_customers c ON CAST(o.customer_id AS STRING) = c.customer_code / +JOIN dim_customers c ON o.customer_id = c.customer_code (removed/omitted); No matching signature for operator = for argument types: INT64, STRING
- **Summary**: A recent commit removed a CAST operation from the join condition in stg_orders.sql, causing a type mismatch error that resulted in zero rows being exported.
- **Confidence rationale**: Base 0.15; +0.15 5 verified claim(s) grounded in evidence; +0.15 change or audit event found in plausible window before first failure; +0.15 independent evidence kinds corroborate claims (config, git_commit, json_record, log_chunk); -0.15 1 ordering or timezone risk(s) in root-cause chain; -0.30 4 missing evidence item(s); Final 0.15 (low)

## Verified Claims
- **C1** (E-012): Commit 1068460f4c changed sql/stg_orders.sql: removed -JOIN dim_customers c ON CAST(o.customer_id AS STRING) = c.customer_code / added +JOIN dim_customers c ON o.customer_id = c.customer_code | quote: "-JOIN dim_customers c ON CAST(o.customer_id AS STRING) = c.customer_code
+JOIN dim_customers c ON o.customer_id = c.customer_code"
- **C2** (E-002): Config/data evidence config (E-002): level: DEBUG | quote: "level: DEBUG"
- **C3** (E-011): Symptom log_chunk evidence (E-011): 2026-12-18T06:01:00Z ERROR pubsub_relay Deadline exceeded publishing telemetry batch 1 | quote: "2026-12-18T06:01:00Z ERROR pubsub_relay Deadline exceeded publishing telemetry batch 1"
- **C5** (E-007): Supporting json_record evidence (E-007): "component": "stg_orders_sql", "errorResult": { "message": "No matching signature for operator = for argument types: INT64, STRING", "reason": "invalidQuery" }, "job_id": "bqjob_r6 | quote: ""component": "stg_orders_sql", "errorResult": { "message": "No matching signature for operator = for argument types: INT64, STRING", "reason": "invalidQuery" }, "job_id": "bqjob_r695_rev","
- **C6** (E-009): Symptom json_record evidence (E-009): "state": "failed", "task": "stg_orders_sql" } | quote: ""state": "failed", "task": "stg_orders_sql" }"

## Missing Evidence
- No data evidence found: source column samples for referenced expressions
- Graph warning: 6 unparseable SQL snippet(s) skipped (e.g. E-012, E-014, E-015)
- verified supporting quote for rejected claim(s)
- No audit or IAM log evidence found: check administrative, permission, or policy changes before the anomaly

## Verification Notes
- Removed claim `C4`
- Ordering risk: Overlapping time span (1 overlapping pairs; examples: E-007 inside E-011): ordering within that window is unresolved; a narrower line-level search is needed.
- Ordering risk: cause and symptom evidence time spans overlap; ordering is unresolved

## Stage Timing (seconds)
- intake: 0.031s
- graph_timeline: 0.002s
- triage: 23.092s
- investigate: 60.290s
- diagnose: 10.295s
- total: 93.720s
- Investigation status: COMPLETE (max widening iterations (1) reached)
