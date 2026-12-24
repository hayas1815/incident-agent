# Incident Report: sql_error_dev

- **Is real incident**: `True`
- **Failure domain**: `sql_or_transformation_error`
- **Severity**: `high`
- **First affected component**: `stg_orders_sql`
- **Confidence**: `medium` (0.55)
- **Approval gate**: `PENDING`

## Diagnosis
- **Symptom**: Revenue mart daily export produced zero rows due to a SQL execution error in stg_orders_sql.
- **Root cause**: A recent edit modified a join, cast, filter, or expression in stg_orders_sql
- **Summary**: A recent refactor removed a CAST operation around o.customer_id in the join condition of stg_orders_sql, causing a type mismatch (INT64 vs STRING) that prevented query execution and resulted in zero rows exported.
- **Confidence rationale**: Base 0.15; +0.15 2 verified claim(s) grounded in evidence; +0.15 change or audit event found in plausible window before first failure; +0.15 cause evidence precedes symptom evidence with non-overlapping spans; +0.15 independent evidence kinds corroborate claims (git_commit, json_record); -0.20 2 missing evidence item(s); Final 0.55 (medium)

## Verified Claims
- **C1** (E-012): A recent edit modified a join, cast, filter, or expression in stg_orders_sql: refactor: simplify join expression | quote: "refactor: simplify join expression"
- **C2** (E-007): Corroborating json_record evidence (E-007): "message": "No matching signature for operator = for argument types: INT64, STRING", | quote: ""message": "No matching signature for operator = for argument types: INT64, STRING","

## Missing Evidence
- No data evidence found: source column samples for referenced expressions
- Graph warning: 7 unparseable SQL snippet(s) skipped (e.g. E-012, E-014, E-015)

## Verification Notes
- Ordering risk: Overlapping time span (14 overlapping pairs; examples: E-007 inside E-011, E-007 inside E-016, E-007 inside E-017): ordering within that window is unresolved; a narrower line-level search is needed.

## Stage Timing (seconds)
- intake: 0.039s
- graph_timeline: 0.002s
- triage: 19.154s
- investigate: 26.762s
- diagnose: 4.997s
- total: 50.965s
- Investigation status: COMPLETE (max widening iterations (1) reached)
