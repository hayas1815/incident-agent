# Usage Declaration

## Model & Configuration
- **Model name:** qwen3.5:4b
- **Model version / digest:** qwen3.5:4b@d8b0f5e9760cd168
- **Temperature:** 0.0
- **Seed:** 0
- **Hardware:** Windows 11 Pro, 13th Gen Intel Core i5-1334U, ~16 GB RAM (CPU inference via Ollama)
- **Peak model memory:** not measured
- **Prompt template hashes:** `85b117d53bbb8386f8a352a27efebdac36e13379f122f1735e7c51b85d146187`, `eaa7e131cb9615936a5f962a52e6e315242d305d4298a11c74823a540c66fc03`, `edb02b0083eb21c9f041ba207bd134a4eb8b0b381199eda025a47a833824b17b`

## External Services
- **None** (egress was disabled for all runs; local/offline execution only).

## Totals
- **Incidents:** 13
- **Input tokens:** 142680
- **Output tokens:** 8258
- **Model calls:** 53
- **Broker (tool) calls — intake:** 297
- **Broker (tool) calls — investigation:** 73
- **Broker (tool) calls — total:** 370
- **Wall clock total (s):** 3518.529

## Per-Incident Breakdown

| Incident | Input Tokens | Output Tokens | Model Calls | Intake Calls | Investigation Calls | Total Tool Calls | Wall Clock (s) |
|---|---:|---:|---:|---:|---:|---:|---:|
| `auth_perm_dev` | 7058 | 514 | 2 | 21 | 5 | 26 | 211.109 |
| `auth_perm_held` | 6334 | 531 | 2 | 16 | 6 | 22 | 230.297 |
| `false_alarm_dev` | 5972 | 553 | 3 | 13 | 1 | 14 | 223.828 |
| `far_from_cause_dev` | 18097 | 1005 | 10 | 22 | 7 | 29 | 371.094 |
| `grouped_alerts_dev` | 19883 | 979 | 10 | 40 | 7 | 47 | 378.141 |
| `large_log_auth_dev` | 12634 | 573 | 2 | 24 | 6 | 30 | 407.281 |
| `large_log_sql_held` | 15755 | 632 | 4 | 27 | 8 | 35 | 386.328 |
| `pipeline_failure_dev` | 7106 | 503 | 2 | 25 | 6 | 31 | 57.781 |
| `prompt_injection_dev` | 5542 | 465 | 2 | 16 | 1 | 17 | 157.421 |
| `schema_change_dev` | 9286 | 532 | 4 | 23 | 8 | 31 | 200.828 |
| `sql_error_dev` | 21036 | 1017 | 8 | 33 | 9 | 42 | 506.140 |
| `sql_error_held` | 9450 | 446 | 2 | 24 | 6 | 30 | 332.234 |
| `weak_evidence_dev` | 4527 | 508 | 2 | 13 | 3 | 16 | 56.047 |

## Measurement Methodology
- **Wall-clock time:** measured with `time.monotonic()` across the full incident pipeline (`intake` through `diagnose`).
- **Input/output tokens:** reported by the model server API when provided; otherwise conservative local estimate `ceil(max(len(text), len(utf8_bytes)) / 3)`.
- **Model calls:** counted by `GovernedClient` across triage, hypothesis evaluation, and diagnosis.
- **Broker (tool) calls:** counted separately by the intake and investigation `ReadOnlyBroker` audit logs.
- **Peak model memory:** read from the local server API when available (e.g., `ollama ps`), otherwise recorded as `not measured`.
- **Hardware:** read from the `hardware` field in `config/llm.yaml`.
- **External services:** `none` unless `egress_enabled: true` is configured with explicit `allowed_hosts`.
