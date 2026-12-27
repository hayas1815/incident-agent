# Incident Report: weak_evidence_dev

- **Is real incident**: `True`
- **Failure domain**: `data_pipeline_failure`
- **Severity**: `medium`
- **First affected component**: `downstream_publish`
- **Confidence**: `low` (0.15)
- **Approval gate**: `PENDING`

## Initial abnormal signal
- **S-001** (ticket.md, none): # Incident Ticket

Downstream publish lagged 42 minutes on 2026-12-18.

## Affected components
- **First affected component**: `downstream_publish`
- **Dependency graph**: not available in evidence

## Investigation activities
- **Tool calls**: 16 (files=16)
- **Model calls**: 2
- **Loops**: 1
- **Hypotheses**: 2 open / 0 closed (total 2)

## Diagnosis
- **Symptom**: Downstream publish task (run_id: pub_77) entered delayed state with a 42-minute duration on 2026-12-18.
- **Root cause**: None (not verified)
- **Summary**: A downstream publish job experienced significant latency due to an unknown cause; historical context suggests similar delays may stem from DNS TTL misconfigurations or resource constraints.
- **Confidence rationale**: Base 0.15; +0.15 6 verified claim(s) grounded in evidence; +0.15 independent evidence kinds corroborate claims (json_record, log_search_excerpt, text_chunk); -0.30 5 missing evidence item(s); capped at low: no verified root-cause claim; Final 0.15 (low)

## Verified Claims
- **C1** (E-004): Symptom json_record evidence (E-004): "run_id": "pub_77", | quote: ""run_id": "pub_77","
- **C2** (E-002): Supporting text_chunk evidence (E-002): Downstream publish lagged 42 minutes on 2026-12-18. | quote: "Downstream publish lagged 42 minutes on 2026-12-18."
- **C3** (E-001): Corroborating json_record evidence (E-001): "timezone": "UTC" | quote: ""timezone": "UTC""
- **C4** (E-003): Corroborating text_chunk evidence (E-003): Last quarter a short DNS TTL misconfiguration caused publish lag. | quote: "Last quarter a short DNS TTL misconfiguration caused publish lag."
- **C5** (E-006): Corroborating log_search_excerpt evidence (E-006): 6 "state": "delayed", | quote: "6 "state": "delayed","
- **C6** (E-005): Corroborating log_search_excerpt evidence (E-005): 4> "run_id": "pub_77", | quote: "4> "run_id": "pub_77","

## Missing Evidence
- No logs evidence found: Inspect worker logs for resource exhaustion or task crash markers
- No git evidence found: Check recent job code edits affecting aggregation or retries
- No lineage evidence found: Verify downstream impact and upstream volume changes
- direct verified evidence establishing root cause
- No audit or IAM log evidence found: check administrative, permission, or policy changes before the anomaly

## Verification Notes

## Stage Timing (seconds)
- intake: 0.003s
- graph_timeline: 0.000s
- triage: 14.834s
- investigate: 12.229s
- diagnose: 9.261s
- total: 36.337s
- Investigation status: COMPLETE (no new evidence found during widening)
