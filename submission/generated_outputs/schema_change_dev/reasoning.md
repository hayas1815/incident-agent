# Incident Report: schema_change_dev

- **Is real incident**: `True`
- **Failure domain**: `schema_or_data_contract_change`
- **Severity**: `high`
- **First affected component**: `customers_bq_load`
- **Confidence**: `low` (0.00)
- **Approval gate**: `PENDING`

## Diagnosis
- **Symptom**: BigQuery customers load job failed with error 'Field customer_id not found in source file'
- **Root cause**: None (not verified)
- **Summary**: No root cause verified from available evidence.
- **Confidence rationale**: Base 0.15; +0.15 change or audit event found in plausible window before first failure; -0.30 4 missing evidence item(s); capped at low: no verified root-cause claim; Final 0.00 (low)

## Verified Claims
- (none)

## Missing Evidence
- Missing lineage: Identify the upstream producer feeding the failing loader
- Evidence of upstream producer field changes or schema drift
- Confirmation that the source file format changed between E-007 and E-008
- direct verified evidence establishing root cause

## Verification Notes

## Stage Timing (seconds)
- intake: 0.030s
- graph_timeline: 0.001s
- triage: 11.376s
- investigate: 12.503s
- diagnose: 5.762s
- total: 29.681s
- Investigation status: COMPLETE (max widening iterations (1) reached)
