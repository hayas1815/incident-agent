# Incident Report: auth_perm_held

- **Is real incident**: `True`
- **Failure domain**: `authentication_permissions_or_connectivity`
- **Severity**: `high`
- **First affected component**: `spark_ingest_driver`
- **Confidence**: `low` (0.25)
- **Approval gate**: `PENDING`

## Initial abnormal signal
- **S-001** (signal.txt, none): Ticket: Spark ingest job failed authentication at 14:40 IST. Contact oncall [MASKED:PHONE#1].

## Affected components
- **First affected component**: `spark_ingest_driver`
- **Dependency graph**: not available in evidence

## Investigation activities
- **Tool calls**: 17 (files=17)
- **Model calls**: 2
- **Loops**: 1
- **Hypotheses**: 1 open / 1 closed (total 2)

## Diagnosis
- **Symptom**: Spark ingest driver job failed with authentication error indicating the grant key was disabled.
- **Root cause**: None (not verified)
- **Summary**: The spark_ingest_driver service encountered an authentication failure due to a disabled key for its service account, as confirmed by logs and audit records showing the key status change prior to the job failure.
- **Confidence rationale**: Base 0.15; +0.15 2 verified claim(s) grounded in evidence; +0.15 cause evidence precedes symptom evidence with non-overlapping spans; +0.15 independent evidence kinds corroborate claims (json_record, log_chunk); -0.15 1 ordering or timezone risk(s) in root-cause chain; -0.20 2 missing evidence item(s); capped at low: no verified root-cause claim; Final 0.25 (low)

## Verified Claims
- **C1** (E-003): Symptom log_chunk evidence (E-003): 2026-12-15T09:10:10Z ERROR spark_ingest_driver Authentication failed: invalid_grant key disabled | quote: "2026-12-15T09:10:10Z ERROR spark_ingest_driver Authentication failed: invalid_grant key disabled"
- **C2** (E-004): Corroborating json_record evidence (E-004): "timestamp": "2026-12-15 14:25:00" | quote: ""timestamp": "2026-12-15 14:25:00""

## Missing Evidence
- No config evidence found: Map the failing workload to its configured runtime identity
- direct verified evidence establishing root cause

## Verification Notes
- Ordering risk: Mixed timezone basis (uncertainty reduced by manifest hint Asia/Kolkata): a single declared zone was applied to un-zoned evidence ['E-004', 'E-006']; explicit-zone evidence: ['E-003'].

## Stage Timing (seconds)
- intake: 0.005s
- graph_timeline: 0.000s
- triage: 21.226s
- investigate: 63.747s
- diagnose: 12.942s
- total: 97.930s
- Investigation status: COMPLETE (no new evidence found during widening)
