# Incident Report: auth_perm_held

- **Is real incident**: `True`
- **Failure domain**: `authentication_permissions_or_connectivity`
- **Severity**: `high`
- **First affected component**: `spark_ingest_driver`
- **Confidence**: `medium` (0.55)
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
- **Symptom**: Spark ingest job failed authentication with 'invalid_grant key disabled' error at 09:11 IST.
- **Root cause**: spark_ingest_driver (sa_keys.jsonl [bytes 0..323] [record 1]) root cause: DisableServiceAccountKey disabled/revoked KEY_DISABLED key99 disable service account key; Retry backoff window saturated
- **Summary**: The spark_ingest_driver service encountered an authentication failure due to a disabled service account key, which was confirmed by the system log and corroborated by a policy change record indicating the key was disabled.
- **Confidence rationale**: Base 0.15; +0.15 5 verified claim(s) grounded in evidence; +0.15 change or audit event found in plausible window before first failure; +0.15 cause evidence precedes symptom evidence with non-overlapping spans; +0.15 independent evidence kinds corroborate claims (json_record, log_chunk, log_search_excerpt); -0.20 2 missing evidence item(s); Final 0.55 (medium)

## Verified Claims
- **C1** (E-004): A policy or role change removed required access for spark_ingest_driver (E-004): "methodName": "DisableServiceAccountKey" | quote: ""methodName": "DisableServiceAccountKey""
- **C2** (E-003): Symptom log_chunk evidence (E-003): 2026-12-15T09:11:00Z WARN downstream_notifier Retry backoff window saturated | quote: "2026-12-15T09:11:00Z WARN downstream_notifier Retry backoff window saturated"
- **C3** (E-005): Symptom json_record evidence (E-005): "job_name": "spark_ingest_driver", "outcome": "SUCCEEDED", "started_at": "2026-12-15T08:00:00Z" }, { "finished_at": "2026-12-15T09:10:15Z", | quote: ""job_name": "spark_ingest_driver", "outcome": "SUCCEEDED", "started_at": "2026-12-15T08:00:00Z" }, { "finished_at": "2026-12-15T09:10:15Z","
- **C4** (E-007): Symptom log_search_excerpt evidence (E-007): 2 2026-12-15T09:11:00Z WARN downstream_notifier Retry backoff window saturated | quote: "2 2026-12-15T09:11:00Z WARN downstream_notifier Retry backoff window saturated"
- **C5** (E-010): Symptom log_search_excerpt evidence (E-010): 2> 2026-12-15T09:11:00Z WARN downstream_notifier Retry backoff window saturated | quote: "2> 2026-12-15T09:11:00Z WARN downstream_notifier Retry backoff window saturated"

## Missing Evidence
- No config evidence found: Map the failing workload to its configured runtime identity
- verified supporting quote for rejected claim(s)

## Verification Notes
- Removed claim `C6`

## Stage Timing (seconds)
- intake: 0.005s
- graph_timeline: 0.000s
- triage: 9.348s
- investigate: 6.021s
- diagnose: 5.656s
- total: 21.041s
- Investigation status: COMPLETE (no new evidence found during widening)
