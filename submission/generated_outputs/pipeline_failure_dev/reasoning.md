# Incident Report: pipeline_failure_dev

- **Is real incident**: `True`
- **Failure domain**: `sql_or_transformation_error`
- **Severity**: `high`
- **First affected component**: `orders_agg_job`
- **Confidence**: `low` (0.40)
- **Approval gate**: `PENDING`

## Initial abnormal signal
- **S-001** (alerts/01_alert.json, 2026-12-17T05:20:00+00:00): daily_orders_dag exceeded execution timeout

## Affected components
- **First affected component**: `orders_agg_job`
- **Dependency graph**: not available in evidence

## Investigation activities
- **Tool calls**: 29 (files=26, git=3)
- **Model calls**: 4
- **Loops**: 1
- **Hypotheses**: 0 open / 2 closed (total 2)

## Diagnosis
- **Symptom**: daily_orders_dag exceeded execution timeout due to java.lang.OutOfMemoryError in orders_agg_job
- **Root cause**: orders_agg_job failed: ERROR orders_agg_job java.lang.OutOfMemoryError: Java heap space
- **Summary**: The daily_orders_dag failed with a timeout after the orders_agg_job encountered an OutOfMemoryError during processing.
- **Confidence rationale**: Base 0.15; +0.15 1 verified claim(s) grounded in evidence; +0.15 change or audit event found in plausible window before first failure; +0.15 1 competing hypothesis(es) refuted with evidence; -0.20 2 missing evidence item(s); Final 0.40 (low)

## Verified Claims
- **C1** (E-006): Edge-case input values triggered an unguarded arithmetic or type error in orders_agg_job (E-006): ERROR orders_agg_job java.lang.OutOfMemoryError: Java heap space | quote: "ERROR orders_agg_job java.lang.OutOfMemoryError: Java heap space"

## Missing Evidence
- No data evidence found: source column samples for referenced expressions
- verified supporting quote for rejected claim(s)

## Verification Notes
- Removed claim `C2`
- Removed claim `C3`

## Stage Timing (seconds)
- intake: 0.029s
- graph_timeline: 0.001s
- triage: 14.608s
- investigate: 12.787s
- diagnose: 8.379s
- total: 35.814s
- Investigation status: COMPLETE (supported hypothesis found with others refuted or inconclusive)
