# Incident Report: auth_perm_dev

- **Is real incident**: `True`
- **Failure domain**: `authentication_permissions_or_connectivity`
- **Severity**: `high`
- **First affected component**: `orders_extractor`
- **Confidence**: `medium` (0.50)
- **Approval gate**: `PENDING`

## Initial abnormal signal
- **S-001** (alerts/01_alert.json, 2026-12-18T09:40:00+00:00): Extractor job orders_extractor returned HTTP 403

## Affected components
- **First affected component**: `orders_extractor`
- **Dependency graph**: not available in evidence

## Investigation activities
- **Tool calls**: 22 (files=22)
- **Model calls**: 2
- **Loops**: 1
- **Hypotheses**: 1 open / 1 closed (total 2)

## Diagnosis
- **Symptom**: The orders_extractor job failed with HTTP 403 Access Denied errors on dataset orders_curated.
- **Root cause**: orders_extractor failed: "action": "REMOVE", "member": "serviceAccount:orders-ext@demo-proj.iam.gserviceaccount.com", "role":...
- **Summary**: Orders extractor service lost required BigQuery dataViewer permissions due to a policy removal event.
- **Confidence rationale**: Base 0.15; +0.15 1 verified claim(s) grounded in evidence; +0.15 change or audit event found in plausible window before first failure; +0.15 cause evidence precedes symptom evidence with non-overlapping spans; -0.10 1 missing evidence item(s); Final 0.50 (medium)

## Verified Claims
- **C1** (E-007): A policy or role change removed required access for orders_extractor (E-007): "action": "REMOVE", "member": "serviceAccount:orders-ext@demo-proj.iam.gserviceaccount.com", "role": "roles/bigquery.dataViewer" | quote: ""action": "REMOVE", "member": "serviceAccount:orders-ext@demo-proj.iam.gserviceaccount.com", "role": "roles/bigquery.dataViewer""

## Missing Evidence
- verified supporting quote for rejected claim(s)

## Verification Notes
- Removed claim `C2`
- Removed claim `C3`
- Removed claim `C4`
- Ordering risk: Overlapping time span (1 overlapping pairs; examples: E-009 inside E-006): ordering within that window is unresolved; a narrower line-level search is needed.

## Stage Timing (seconds)
- intake: 0.006s
- graph_timeline: 0.000s
- triage: 24.500s
- investigate: 25.481s
- diagnose: 7.671s
- total: 57.673s
- Investigation status: COMPLETE (no new evidence found during widening)
