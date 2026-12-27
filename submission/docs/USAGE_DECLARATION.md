# Usage Declaration

## Model & Configuration
- **Model name:** qwen3.5:4b
- **Model version / digest:** qwen3.5:4b, qwen3.5:4b@7f3251fa6878a78a
- **Temperature:** 0.0
- **Seed:** 0
- **Hardware:** Apple M4, 16 GB unified memory, macOS 27.3.1
- **Peak model memory:** not measured
- **Prompt template hashes:** `85b117d53bbb8386f8a352a27efebdac36e13379f122f1735e7c51b85d146187`, `eaa7e131cb9615936a5f962a52e6e315242d305d4298a11c74823a540c66fc03`, `edb02b0083eb21c9f041ba207bd134a4eb8b0b381199eda025a47a833824b17b`

## External Services
- **None** (egress was disabled for all runs; local/offline execution only).

## Totals
- **Incidents:** 13
- **Input tokens:** 152644
- **Output tokens:** 9226
- **Model calls:** 55
- **Broker (tool) calls — intake:** 297
- **Broker (tool) calls — investigation:** 73
- **Broker (tool) calls — total:** 370
- **Wall clock total (s):** 604.578

## Per-Incident Breakdown

| Incident | Input Tokens | Output Tokens | Model Calls | Intake Calls | Investigation Calls | Total Tool Calls | Wall Clock (s) |
|---|---:|---:|---:|---:|---:|---:|---:|
| `auth_perm_dev` | 7042 | 652 | 2 | 21 | 5 | 26 | 40.237 |
| `auth_perm_held` | 6336 | 539 | 2 | 16 | 6 | 22 | 21.041 |
| `false_alarm_dev` | 5972 | 443 | 3 | 13 | 1 | 14 | 35.098 |
| `far_from_cause_dev` | 18177 | 1218 | 10 | 22 | 7 | 29 | 67.899 |
| `grouped_alerts_dev` | 19814 | 1078 | 10 | 40 | 7 | 47 | 93.465 |
| `large_log_auth_dev` | 13069 | 468 | 2 | 24 | 5 | 29 | 73.544 |
| `large_log_sql_held` | 17275 | 685 | 4 | 27 | 8 | 35 | 29.376 |
| `pipeline_failure_dev` | 7259 | 570 | 2 | 25 | 6 | 31 | 28.578 |
| `prompt_injection_dev` | 5512 | 483 | 2 | 16 | 1 | 17 | 24.800 |
| `schema_change_dev` | 9004 | 542 | 4 | 23 | 8 | 31 | 23.008 |
| `sql_error_dev` | 25818 | 1287 | 8 | 33 | 9 | 42 | 69.374 |
| `sql_error_held` | 12839 | 705 | 4 | 24 | 7 | 31 | 66.532 |
| `weak_evidence_dev` | 4527 | 556 | 2 | 13 | 3 | 16 | 31.625 |

## Measurement Methodology
- **Wall-clock time:** measured with `time.monotonic()` across the full incident pipeline (`intake` through `diagnose`).
- **Input/output tokens:** reported by the model server API when provided; otherwise conservative local estimate `ceil(max(len(text), len(utf8_bytes)) / 3)`.
- **Model calls:** counted by `GovernedClient` across triage, hypothesis evaluation, and diagnosis.
- **Broker (tool) calls:** counted separately by the intake and investigation `ReadOnlyBroker` audit logs.
- **Peak model memory:** read from the local server API when available (e.g., `ollama ps`), otherwise recorded as `not measured`.
- **Hardware:** read from the `hardware` field in `config/llm.yaml`.
- **External services:** `none` unless `egress_enabled: true` is configured with explicit `allowed_hosts`.
