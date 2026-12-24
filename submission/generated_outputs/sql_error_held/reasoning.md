# Incident Report: sql_error_held

- **Is real incident**: `True`
- **Failure domain**: `sql_or_transformation_error`
- **Severity**: `high`
- **First affected component**: `ledger_rollup_model`
- **Confidence**: `low` (0.40)
- **Approval gate**: `PENDING`

## Initial abnormal signal
- **S-001** (data-quality-watch, 2026-12-14T04:10:00+00:00): Weekly ledger summary job aborted during warehouse step

## Affected components
- **First affected component**: `ledger_rollup_model`
- **Dependency graph**: not available in evidence

## Investigation activities
- **Tool calls**: 31 (files=29, git=2)
- **Model calls**: 4
- **Loops**: 1
- **Hypotheses**: 1 open / 1 closed (total 2)

## Diagnosis
- **Symptom**: Weekly ledger summary job aborted with a division-by-zero error in the warehouse step.
- **Root cause**: None (not verified)
- **Summary**: A recent code change introduced a SQL expression that divides by zero when discount_cnt is 0, causing the weekly ledger rollup job to fail.
- **Confidence rationale**: Base 0.15; +0.15 3 verified claim(s) grounded in evidence; +0.15 cause evidence precedes symptom evidence with non-overlapping spans; +0.15 independent evidence kinds corroborate claims (git_commit, json_record, log_search_excerpt); -0.20 2 missing evidence item(s); capped at low: no verified root-cause claim; Final 0.40 (low)

## Verified Claims
- **C1** (E-019): Symptom log_search_excerpt evidence (E-019): 2 {"component": "cache_warmer", "message": "BI cache prefetch timed out waiting on warm replica", "severity": "ERROR", "timestamp": "2026-12 | quote: "2 {"component": "cache_warmer", "message": "BI cache prefetch timed out waiting on warm replica", "severity": "ERROR", "timestamp": "2026-12-14T09:30:00+05:30"}"
- **C2** (E-005): Corroborating json_record evidence (E-005): "description": "Weekly ledger summary job aborted during warehouse step", | quote: ""description": "Weekly ledger summary job aborted during warehouse step","
- **C3** (E-015): Corroborating git_commit evidence (E-015): +SELECT account_id, gross_amt / NULLIF(discount_cnt, 0) AS avg_disc | quote: "+SELECT account_id, gross_amt / NULLIF(discount_cnt, 0) AS avg_disc"

## Missing Evidence
- Graph warning: 5 unparseable SQL snippet(s) skipped (e.g. E-014, E-015, E-027)
- direct verified evidence establishing root cause

## Verification Notes
- Ordering risk: Overlapping time span (54 overlapping pairs; examples: E-007 inside E-019, E-007 inside E-020, E-007 inside E-021): ordering within that window is unresolved; a narrower line-level search is needed.

## Stage Timing (seconds)
- intake: 0.031s
- graph_timeline: 0.001s
- triage: 12.115s
- investigate: 19.187s
- diagnose: 12.426s
- total: 43.771s
- Investigation status: COMPLETE (max widening iterations (1) reached)
