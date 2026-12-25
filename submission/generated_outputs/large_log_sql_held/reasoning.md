# Incident Report: large_log_sql_held

- **Is real incident**: `True`
- **Failure domain**: `sql_or_transformation_error`
- **Severity**: `high`
- **First affected component**: `sql_or_transformation_error`
- **Confidence**: `low` (0.15)
- **Approval gate**: `PENDING`

## Initial abnormal signal
- **S-001** (data-quality-watch, 2026-12-21T06:48:00+00:00): Nightly invoice rollup job aborted during warehouse transform

## Affected components
- **First affected component**: `sql_or_transformation_error`
- **Dependency graph**: not available in evidence

## Investigation activities
- **Tool calls**: 35 (files=33, git=2)
- **Model calls**: 4
- **Loops**: 1
- **Hypotheses**: 2 open / 0 closed (total 2)

## Diagnosis
- **Symptom**: Nightly invoice rollup job aborted with a 'Cannot divide by zero' error during warehouse transform.
- **Root cause**: sql_or_transformation_error (invoice_rollup.sql) root cause: -SELECT invoice_id, net_amount / NULLIF(unit_count, 0) AS unit_price / +SELECT invoice_id, net_amount / unit_count AS unit_price (removed/omitted); Cannot divide by zero in expression net_amount / unit_count
- **Summary**: A recent code change removed the NULLIF guard for unit_count, causing an arithmetic division-by-zero error when processing invoices with zero units.
- **Confidence rationale**: Base 0.15; +0.15 6 verified claim(s) grounded in evidence; +0.15 change or audit event found in plausible window before first failure; +0.15 independent evidence kinds corroborate claims (config, git_commit, json_record, log_search_excerpt, text_chunk); -0.15 1 ordering or timezone risk(s) in root-cause chain; -0.30 4 missing evidence item(s); capped at low: no verified root-cause claim; Final 0.15 (low)

## Verified Claims
- **C1** (E-030): Commit 6d8a54d5ac changed models/invoice_rollup.sql: removed -SELECT invoice_id, net_amount / NULLIF(unit_count, 0) AS unit_price / added +SELECT invoice_id, net_amount / unit_count AS unit_price | quote: "-SELECT invoice_id, net_amount / NULLIF(unit_count, 0) AS unit_price
+SELECT invoice_id, net_amount / unit_count AS unit_price"
- **C2** (E-004): Config evidence config (E-004): api_key: [MASKED:CLOUD_KEY#1] | quote: "api_key: [MASKED:CLOUD_KEY#1]"
- **C3** (E-038): Symptom log_search_excerpt evidence (E-038): 40004> 2026-12-21T06:42:18Z ERROR invoice_rollup_sql Cannot divide by zero in expression net_amount / unit_count | quote: "40004> 2026-12-21T06:42:18Z ERROR invoice_rollup_sql Cannot divide by zero in expression net_amount / unit_count"
- **C4** (E-006): Supporting json_record evidence (E-006): "description": "Nightly invoice rollup job aborted during warehouse transform", "level": "critical", "name": "SIG-9191", "source": "data-quality-watch", "time": "2026-12-21T06:48:0 | quote: ""description": "Nightly invoice rollup job aborted during warehouse transform", "level": "critical", "name": "SIG-9191", "source": "data-quality-watch", "time": "2026-12-21T06:48:00Z" }"
- **C5** (E-005): Corroborating text_chunk evidence (E-005): A prior run failed after BigQuery slot quota exhaustion. | quote: "A prior run failed after BigQuery slot quota exhaustion."
- **C6** (E-007): Symptom json_record evidence (E-007): "job_name": "invoice_rollup_sql", "outcome": "FAILED", "started_at": "2026-12-21T06:30:00Z" } ] } | quote: ""job_name": "invoice_rollup_sql", "outcome": "FAILED", "started_at": "2026-12-21T06:30:00Z" } ] }"

## Missing Evidence
- Truncated or deferred file (partially read: use search): logs/warehouse_job.log
- Graph warning: 4 unparseable SQL snippet(s) skipped (e.g. E-030, E-031, E-042)
- direct verified evidence establishing root cause
- No audit or IAM log evidence found: check administrative, permission, or policy changes before the anomaly

## Verification Notes
- Ordering risk: cause and symptom evidence time spans overlap; ordering is unresolved

## Stage Timing (seconds)
- intake: 0.087s
- graph_timeline: 0.005s
- triage: 9.532s
- investigate: 15.774s
- diagnose: 5.359s
- total: 30.770s
- Investigation status: COMPLETE (max widening iterations (1) reached)
