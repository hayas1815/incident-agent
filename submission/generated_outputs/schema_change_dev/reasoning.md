# Incident Report: schema_change_dev

- **Is real incident**: `True`
- **Failure domain**: `schema_or_data_contract_change`
- **Severity**: `high`
- **First affected component**: `customers_bq_load`
- **Confidence**: `low` (0.40)
- **Approval gate**: `PENDING`

## Initial abnormal signal
- **S-001** (signal.json, 2026-12-18T07:20:00+00:00): BigQuery customers load job failed during nightly ingest

## Affected components
- **First affected component**: `customers_bq_load`
- **Dependency graph**: not available in evidence

## Investigation activities
- **Tool calls**: 26 (files=25, git=1)
- **Model calls**: 2
- **Loops**: 0
- **Hypotheses**: 0 open / 2 closed (total 2)

## Diagnosis
- **Symptom**: BigQuery customers_bq_load job failed with error 'Field customer_id not found in source file'
- **Root cause**: customers_bq_load failed: "Field customer_id not found in source file"
- **Summary**: Upstream data producer schema change removed required field 'customer_id', causing BigQuery load failure
- **Confidence rationale**: Base 0.15; +0.15 1 verified claim(s) grounded in evidence; +0.15 change or audit event found in plausible window before first failure; +0.15 1 competing hypothesis(es) refuted with evidence; -0.20 2 missing evidence item(s); Final 0.40 (low)

## Verified Claims
- **C1** (E-006): An upstream producer renamed, dropped, or retyped a field consumed by customers_bq_load (E-006): "Field customer_id not found in source file" | quote: ""Field customer_id not found in source file""

## Missing Evidence
- No lineage evidence found: Identify the upstream producer feeding the failing loader
- verified supporting quote for rejected claim(s)

## Verification Notes
- Removed claim `C2`
- Removed claim `C3`
- Removed claim `C4`

## Stage Timing (seconds)
- intake: 0.031s
- graph_timeline: 0.001s
- triage: 12.292s
- investigate: 7.144s
- diagnose: 4.315s
- total: 23.792s
- Investigation status: COMPLETE (supported hypothesis found with others refuted or inconclusive)
