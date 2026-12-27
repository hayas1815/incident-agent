# Incident Report: auth_perm_dev

- **Is real incident**: `True`
- **Failure domain**: `authentication_permissions_or_connectivity`
- **Severity**: `high`
- **First affected component**: `orders_extractor`
- **Confidence**: `medium` (0.60)
- **Approval gate**: `PENDING`

## Initial abnormal signal
- **S-001** (alerts/01_alert.json, 2026-12-18T09:40:00+00:00): Extractor job orders_extractor returned HTTP 403

## Affected components
- **First affected component**: `orders_extractor`
- **Dependency graph**: not available in evidence

## Investigation activities
- **Tool calls**: 26 (files=26)
- **Model calls**: 2
- **Loops**: 0
- **Hypotheses**: 1 open / 1 closed (total 2)

## Diagnosis
- **Symptom**: The orders_extractor job failed with an HTTP 403 Access Denied error when attempting to access the dataset orders_curated.
- **Root cause**: orders_extractor (cloud_audit.json [bytes 0..542] [record 1]) root cause: REMOVE disabled/revoked SetIamPolicy roles/bigquery.dataViewer orders_curated remove; Access denied: HTTP 403 on dataset orders_curated
- **Summary**: A recent policy change removed the dataViewer role for the orders-ext service account, causing the orders_extractor job to fail due to lack of required permissions.
- **Confidence rationale**: Base 0.15; +0.15 6 verified claim(s) grounded in evidence; +0.15 change or audit event found in plausible window before first failure; +0.15 independent evidence kinds corroborate claims (config, json_record, log_search_excerpt); Final 0.60 (medium)

## Verified Claims
- **C1** (E-007): A credential or key used by orders_extractor was disabled, rotated, or expired (E-007): "action": "REMOVE", "member": "serviceAccount:orders-ext@demo-proj.iam.gserviceaccount.com" | quote: ""action": "REMOVE", "member": "serviceAccount:orders-ext@demo-proj.iam.gserviceaccount.com""
- **C2** (E-002): Config/data evidence config (E-002): service_account: orders-ext@demo-proj.iam.gserviceaccount.com | quote: "service_account: orders-ext@demo-proj.iam.gserviceaccount.com"
- **C3** (E-009): Symptom log_search_excerpt evidence (E-009): 5> 2026-12-18T09:35:01Z ERROR orders_extractor Access denied: HTTP 403 on dataset orders_curated | quote: "5> 2026-12-18T09:35:01Z ERROR orders_extractor Access denied: HTTP 403 on dataset orders_curated"
- **C4** (E-003): Supporting json_record evidence (E-003): "summary": "Extractor job orders_extractor returned HTTP 403", | quote: ""summary": "Extractor job orders_extractor returned HTTP 403","
- **C5** (E-005): Symptom json_record evidence (E-005): "state": "failed", "task": "orders_extractor" } | quote: ""state": "failed", "task": "orders_extractor" }"
- **C6** (E-018): Symptom log_search_excerpt evidence (E-018): 5 2026-12-18T09:35:01Z ERROR orders_extractor Access denied: HTTP 403 on dataset orders_curated | quote: "5 2026-12-18T09:35:01Z ERROR orders_extractor Access denied: HTTP 403 on dataset orders_curated"

## Missing Evidence
- (none)

## Verification Notes

## Stage Timing (seconds)
- intake: 0.006s
- graph_timeline: 0.000s
- triage: 15.287s
- investigate: 15.901s
- diagnose: 9.033s
- total: 40.237s
- Investigation status: COMPLETE (supported hypothesis found with others refuted or inconclusive)
