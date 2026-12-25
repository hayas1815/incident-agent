# Incident Report: auth_perm_held

- **Is real incident**: `True`
- **Failure domain**: `authentication_permissions_or_connectivity`
- **Severity**: `high`
- **First affected component**: `spark_ingest_driver`
- **Confidence**: `medium` (0.50)
- **Approval gate**: `PENDING`

## Initial abnormal signal
- **S-001** (signal.txt, none): Ticket: Spark ingest job failed authentication at 14:40 IST. Contact oncall [MASKED:PHONE#1].

## Affected components
- **First affected component**: `spark_ingest_driver`
- **Dependency graph**: not available in evidence

## Investigation activities
- **Tool calls**: 22 (files=22)
- **Model calls**: 2
- **Loops**: 1
- **Hypotheses**: 1 open / 1 closed (total 2)

## Diagnosis
- **Symptom**: spark_ingest_driver job failed with authentication error indicating the service account key was disabled
- **Root cause**: spark_ingest_driver (sa_keys.jsonl [bytes 0..323] [record 1]) root cause: DisableServiceAccountKey disabled/revoked key99; invalid_grant key disabled
- **Summary**: The spark_ingest_driver job failed due to an invalid_grant error caused by a disabled service account key, which occurred after a policy change removing required access.
- **Confidence rationale**: Base 0.15; +0.15 6 verified claim(s) grounded in evidence; +0.15 change or audit event found in plausible window before first failure; +0.15 cause evidence precedes symptom evidence with non-overlapping spans; +0.15 independent evidence kinds corroborate claims (json_record, log_chunk, log_search_excerpt); -0.15 1 ordering or timezone risk(s) in root-cause chain; -0.10 1 missing evidence item(s); Final 0.50 (medium)

## Verified Claims
- **C1** (E-004): A policy or role change removed required access for spark_ingest_driver (E-004): "methodName": "DisableServiceAccountKey" | quote: ""methodName": "DisableServiceAccountKey""
- **C2** (E-003): Symptom log_chunk evidence (E-003): 2026-12-15T09:10:10Z ERROR spark_ingest_driver Authentication failed: invalid_grant key disabled | quote: "2026-12-15T09:10:10Z ERROR spark_ingest_driver Authentication failed: invalid_grant key disabled"
- **C3** (E-005): Symptom json_record evidence (E-005): "job_name": "spark_ingest_driver", "outcome": "FAILED", "started_at": "2026-12-15T09:09:30Z" } ] } | quote: ""job_name": "spark_ingest_driver", "outcome": "FAILED", "started_at": "2026-12-15T09:09:30Z" } ] }"
- **C4** (E-007): Symptom log_search_excerpt evidence (E-007): 1> 2026-12-15T09:10:10Z ERROR spark_ingest_driver Authentication failed: invalid_grant key disabled | quote: "1> 2026-12-15T09:10:10Z ERROR spark_ingest_driver Authentication failed: invalid_grant key disabled"
- **C5** (E-009): Corroborating log_search_excerpt evidence (E-009): 14 "outcome": "FAILED", | quote: "14 "outcome": "FAILED","
- **C6** (E-010): Symptom log_search_excerpt evidence (E-010): 1 2026-12-15T09:10:10Z ERROR spark_ingest_driver Authentication failed: invalid_grant key disabled | quote: "1 2026-12-15T09:10:10Z ERROR spark_ingest_driver Authentication failed: invalid_grant key disabled"

## Missing Evidence
- No config evidence found: Map the failing workload to its configured runtime identity

## Verification Notes
- Ordering risk: Mixed timezone basis (uncertainty reduced by manifest hint Asia/Kolkata): a single declared zone was applied to un-zoned evidence ['E-004']; explicit-zone evidence: ['E-003'].

## Stage Timing (seconds)
- intake: 0.004s
- graph_timeline: 0.000s
- triage: 8.536s
- investigate: 12.515s
- diagnose: 9.044s
- total: 30.111s
- Investigation status: COMPLETE (no new evidence found during widening)
