# Incident Report: sql_error_held

- **Is real incident**: `True`
- **Failure domain**: `sql_or_transformation_error`
- **Severity**: `high`
- **First affected component**: `ledger_rollup_model`
- **Confidence**: `low` (0.30)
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
- **Hypotheses**: 0 open / 2 closed (total 2)

## Diagnosis
- **Symptom**: Weekly ledger summary job aborted with a division by zero error in the warehouse step.
- **Root cause**: ledger_rollup_model (ledger_rollup.sql) root cause: -SELECT account_id, gross_amt / NULLIF(discount_cnt, 0) AS avg_disc / +SELECT account_id, gross_amt / discount_cnt AS avg_disc (removed/omitted); Division by zero: 100 / 0
- **Summary**: A recent code change removed a NULLIF guard for discount_cnt, causing a division by zero error when input data contained zero values.
- **Confidence rationale**: Base 0.15; +0.15 5 verified claim(s) grounded in evidence; +0.15 change or audit event found in plausible window before first failure; +0.15 independent evidence kinds corroborate claims (git_commit, json_record, jsonl_record, log_search_excerpt, text_chunk); -0.30 3 missing evidence item(s); Final 0.30 (low)

## Verified Claims
- **C1** (E-012): A recent edit modified a join, cast, filter, or expression in ledger_rollup_model (E-012): "component": "ledger_rollup_model", "message": "Division by zero: 100 / 0", "severity": "ERROR", "timestamp": "2026-12-14T09:36:12+05:30" } | quote: ""component": "ledger_rollup_model", "message": "Division by zero: 100 / 0", "severity": "ERROR", "timestamp": "2026-12-14T09:36:12+05:30" }"
- **C2** (E-014): Commit 7199bc08f0 changed models/ledger_rollup.sql: removed -SELECT account_id, gross_amt / NULLIF(discount_cnt, 0) AS avg_disc / added +SELECT account_id, gross_amt / discount_cnt AS avg_disc | quote: "-SELECT account_id, gross_amt / NULLIF(discount_cnt, 0) AS avg_disc
+SELECT account_id, gross_amt / discount_cnt AS avg_disc"
- **C3** (E-019): Symptom log_search_excerpt evidence (E-019): 5 {"component": "cache_warmer", "message": "BI cache prefetch timed out waiting on warm replica", "severity": "ERROR", "timestamp": "2026-12-14T09:30:00+05:30"} 6 {"component": "le | quote: "5 {"component": "cache_warmer", "message": "BI cache prefetch timed out waiting on warm replica", "severity": "ERROR", "timestamp": "2026-12-14T09:30:00+05:30"} 6 {"component": "ledger_rollup_model", "message": "Division by zero: 100 / 0","
- **C5** (E-006): Supporting json_record evidence (E-006): "job_name": "ledger_rollup_model", "outcome": "SUCCEEDED", "started_at": "2026-12-13T18:00:00+05:30" }, { "finished_at": "2026-12-14T09:36:14+05:30", | quote: ""job_name": "ledger_rollup_model", "outcome": "SUCCEEDED", "started_at": "2026-12-13T18:00:00+05:30" }, { "finished_at": "2026-12-14T09:36:14+05:30","
- **C6** (E-003): Supporting text_chunk evidence (E-003): SELECT account_id, gross_amt / discount_cnt AS avg_disc | quote: "SELECT account_id, gross_amt / discount_cnt AS avg_disc"

## Missing Evidence
- Graph warning: 4 unparseable SQL snippet(s) skipped (e.g. E-014, E-015, E-028)
- verified supporting quote for rejected claim(s)
- No audit or IAM log evidence found: check administrative, permission, or policy changes before the anomaly

## Verification Notes
- Removed claim `C4`

## Stage Timing (seconds)
- intake: 0.033s
- graph_timeline: 0.001s
- triage: 31.933s
- investigate: 17.989s
- diagnose: 16.563s
- total: 66.532s
- Investigation status: COMPLETE (max widening iterations (1) reached)
