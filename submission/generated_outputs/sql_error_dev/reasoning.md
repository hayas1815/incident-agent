# Incident Report: sql_error_dev

- **Is real incident**: `True`
- **Failure domain**: `sql_or_transformation_error`
- **Severity**: `high`
- **First affected component**: `stg_orders_sql`
- **Confidence**: `medium` (0.45)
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
- **Hypotheses**: 2 open / 2 closed (total 4)

## Diagnosis
- **Symptom**: Revenue mart daily export produced zero rows with a SQL type mismatch error.
- **Root cause**: stg_orders_sql failed: "message": "No matching signature for operator = for argument types: INT64, STRING",; preceded by Commit 1068460f4c changed sql/stg_orders.sql: removed -JOIN dim_customers c ON CAST(o.customer_id AS STRING) = c.customer_code / added +JOIN dim_customers c ON...
- **Summary**: A recent commit removed a CAST operation in the join condition for stg_orders.sql, causing a type mismatch between INT64 and STRING that resulted in zero rows being exported.
- **Confidence rationale**: Base 0.15; +0.15 2 verified claim(s) grounded in evidence; +0.15 change or audit event found in plausible window before first failure; +0.15 cause evidence precedes symptom evidence with non-overlapping spans; +0.15 independent evidence kinds corroborate claims (git_commit, json_record); -0.30 3 missing evidence item(s); Final 0.45 (medium)

## Verified Claims
- **C1** (E-012): Commit 1068460f4c changed sql/stg_orders.sql: removed -JOIN dim_customers c ON CAST(o.customer_id AS STRING) = c.customer_code / added +JOIN dim_customers c ON o.customer_id = c.customer_code | quote: "-JOIN dim_customers c ON CAST(o.customer_id AS STRING) = c.customer_code
+JOIN dim_customers c ON o.customer_id = c.customer_code"
- **C2** (E-007): Symptom json_record evidence (E-007): "message": "No matching signature for operator = for argument types: INT64, STRING", | quote: ""message": "No matching signature for operator = for argument types: INT64, STRING","

## Missing Evidence
- No data evidence found: source column samples for referenced expressions
- Graph warning: 7 unparseable SQL snippet(s) skipped (e.g. E-012, E-014, E-015)
- verified supporting quote for rejected claim(s)

## Verification Notes
- Removed claim `C3`
- Removed claim `C4`
- Ordering risk: Overlapping time span (14 overlapping pairs; examples: E-007 inside E-011, E-007 inside E-016, E-007 inside E-017): ordering within that window is unresolved; a narrower line-level search is needed.

## Stage Timing (seconds)
- intake: 0.036s
- graph_timeline: 0.002s
- triage: 18.000s
- investigate: 56.777s
- diagnose: 5.080s
- total: 79.905s
- Investigation status: COMPLETE (max widening iterations (1) reached)
