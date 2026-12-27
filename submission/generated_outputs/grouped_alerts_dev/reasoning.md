# Incident Report: grouped_alerts_dev

- **Is real incident**: `True`
- **Failure domain**: `infrastructure_or_configuration_change`
- **Severity**: `high`
- **First affected component**: `svc_checkout`
- **Confidence**: `low` (0.35)
- **Approval gate**: `PENDING`

## Initial abnormal signal
- **S-001** (svc_checkout, 2026-12-18T15:15:00+00:00): Checkout API p99 latency breached SLO
- **S-002** (svc_billing, 2026-12-18T15:16:00+00:00): Billing worker requests timing out
- **S-003** (svc_reporting, 2026-12-18T15:17:00+00:00): Reporting jobs failing to return results
- **S-004** (svc_sync, 2026-12-18T15:18:00+00:00): Sync daemon health check failing

## Affected components
- **First affected component**: `svc_checkout`
- **Upstream chain**: shared_pool_cfg
- **Downstream blast radius**: (none)

## Investigation activities
- **Tool calls**: 47 (files=45, git=2)
- **Model calls**: 10
- **Loops**: 1
- **Hypotheses**: 4 open / 1 closed (total 5)

## Diagnosis
- **Symptom**: Checkout API connection pool exhausted and p99 latency breached SLO; billing worker requests timing out.
- **Root cause**: svc_checkout (shared_pool.yaml) root cause: -max_connections: 40 / +max_connections: 6 (removed/omitted) (reduced/lowered limit); connection pool exhausted
- **Summary**: A recent configuration change reduced the shared connection pool limit from 40 to 6, causing downstream services (checkout, billing) to experience connection exhaustion and request timeouts.
- **Confidence rationale**: Base 0.15; +0.15 6 verified claim(s) grounded in evidence; +0.15 change or audit event found in plausible window before first failure; +0.15 independent evidence kinds corroborate claims (config, git_commit, json_record, log_chunk); -0.15 1 ordering or timezone risk(s) in root-cause chain; -0.10 1 missing evidence item(s); Final 0.35 (low)

## Verified Claims
- **C1** (E-009): A recent environment flag or endpoint change misrouted svc_billing (E-009): "summary": "Billing worker requests timing out" | quote: ""summary": "Billing worker requests timing out""
- **C2** (E-014): Commit 104a693144 changed configs/shared_pool.yaml: removed -max_connections: 40 / added +max_connections: 6 | quote: "-max_connections: 40
+max_connections: 6"
- **C3** (E-002): Config/data evidence config (E-002): max_connections: 6 | quote: "max_connections: 6"
- **C4** (E-004): Symptom log_chunk evidence (E-004): 2026-12-18T15:15:00Z ERROR svc_checkout Checkout API connection pool exhausted | quote: "2026-12-18T15:15:00Z ERROR svc_checkout Checkout API connection pool exhausted"
- **C5** (E-011): Supporting json_record evidence (E-011): "summary": "Checkout API p99 latency breached SLO", | quote: ""summary": "Checkout API p99 latency breached SLO","
- **C6** (E-003): Supporting config evidence (E-003): max_connections: 6 | quote: "max_connections: 6"

## Missing Evidence
- No audit or IAM log evidence found: check administrative, permission, or policy changes before the anomaly

## Verification Notes
- Ordering risk: cause and symptom evidence time spans overlap; ordering is unresolved

## Stage Timing (seconds)
- intake: 0.034s
- graph_timeline: 0.001s
- triage: 12.271s
- investigate: 54.545s
- diagnose: 14.296s
- total: 81.157s
- Investigation status: COMPLETE (max widening iterations (1) reached)
