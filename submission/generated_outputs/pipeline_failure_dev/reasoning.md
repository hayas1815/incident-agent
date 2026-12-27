# Incident Report: pipeline_failure_dev

- **Is real incident**: `True`
- **Failure domain**: `data_pipeline_failure`
- **Severity**: `high`
- **First affected component**: `orders_agg_job`
- **Confidence**: `medium` (0.55)
- **Approval gate**: `PENDING`

## Initial abnormal signal
- **S-001** (alerts/01_alert.json, 2026-12-17T05:20:00+00:00): daily_orders_dag exceeded execution timeout

## Affected components
- **First affected component**: `orders_agg_job`
- **Dependency graph**: not available in evidence

## Investigation activities
- **Tool calls**: 31 (files=30, git=1)
- **Model calls**: 2
- **Loops**: 0
- **Hypotheses**: 0 open / 2 closed (total 2)

## Diagnosis
- **Symptom**: The daily_orders_dag failed with an OutOfMemoryError due to excessive memory usage during shuffling.
- **Root cause**: orders_agg_job (orders_agg.py) root cause: -    totals = events | beam.CombinePerKey(sum) / +    totals = events | beam.GroupByKey() (removed/omitted); java.lang.OutOfMemoryError: Java heap space
- **Summary**: A recent code change replaced CombinePerKey with GroupByKey in orders_agg_job, which increased memory consumption and caused the job to fail with an OutOfMemoryError.
- **Confidence rationale**: Base 0.15; +0.15 6 verified claim(s) grounded in evidence; +0.15 change or audit event found in plausible window before first failure; +0.15 1 competing hypothesis(es) refuted with evidence; +0.15 independent evidence kinds corroborate claims (config, git_commit, json_record, log_search_excerpt); -0.20 2 missing evidence item(s); Final 0.55 (medium)

## Verified Claims
- **C1** (E-010): Commit 3d617149a1 changed jobs/orders_agg.py: removed -    totals = events | beam.CombinePerKey(sum) / added +    totals = events | beam.GroupByKey() | quote: "-    totals = events | beam.CombinePerKey(sum)
+    totals = events | beam.GroupByKey()"
- **C2** (E-003): Config/data evidence config (E-003): job_name: orders_agg_job worker_type: n2-standard-4 api_key: [MASKED:CLOUD_KEY#1] | quote: "job_name: orders_agg_job worker_type: n2-standard-4 api_key: [MASKED:CLOUD_KEY#1]"
- **C3** (E-015): Symptom log_search_excerpt evidence (E-015): 1> 2026-12-17T05:09:10Z FATAL metrics_exporter Socket closed by collector host | quote: "1> 2026-12-17T05:09:10Z FATAL metrics_exporter Socket closed by collector host"
- **C4** (E-005): Supporting json_record evidence (E-005): "title": "daily_orders_dag exceeded execution timeout" | quote: ""title": "daily_orders_dag exceeded execution timeout""
- **C5** (E-008): Symptom json_record evidence (E-008): "state": "failed", "task": "orders_agg_job" } | quote: ""state": "failed", "task": "orders_agg_job" }"
- **C6** (E-017): Symptom log_search_excerpt evidence (E-017): 1 2026-12-17T05:09:10Z FATAL metrics_exporter Socket closed by collector host | quote: "1 2026-12-17T05:09:10Z FATAL metrics_exporter Socket closed by collector host"

## Missing Evidence
- No lineage evidence found: Verify downstream impact and upstream volume changes
- No audit or IAM log evidence found: check administrative, permission, or policy changes before the anomaly

## Verification Notes

## Stage Timing (seconds)
- intake: 0.032s
- graph_timeline: 0.001s
- triage: 15.434s
- investigate: 7.078s
- diagnose: 6.022s
- total: 28.578s
- Investigation status: COMPLETE (supported hypothesis found with others refuted or inconclusive)
