# Usage Declaration

## Model & Configuration
- **Model name:** qwen3.5:4b
- **Model version / digest:** qwen3.5:4b@7f3251fa6878a78a
- **Temperature:** 0.0
- **Seed:** 0
- **Hardware:** Apple M4, 16 GB unified memory, macOS 27.3.1
- **Peak model memory:** not measured
- **Prompt template hashes:** `85b117d53bbb8386f8a352a27efebdac36e13379f122f1735e7c51b85d146187`, `eaa7e131cb9615936a5f962a52e6e315242d305d4298a11c74823a540c66fc03`, `edb02b0083eb21c9f041ba207bd134a4eb8b0b381199eda025a47a833824b17b`

## External Services
- **None** (egress was disabled for all runs; local/offline execution only).

## Totals
- **Incidents:** 13
- **Input tokens:** 146739
- **Output tokens:** 8884
- **Model calls:** 55
- **Broker (tool) calls — intake:** 297
- **Broker (tool) calls — investigation:** 73
- **Broker (tool) calls — total:** 370
- **Wall clock total (s):** 795.180

## Per-Incident Breakdown

| Incident | Input Tokens | Output Tokens | Model Calls | Intake Calls | Investigation Calls | Total Tool Calls | Wall Clock (s) |
|---|---:|---:|---:|---:|---:|---:|---:|
| `auth_perm_dev` | 6983 | 600 | 2 | 21 | 5 | 26 | 53.674 |
| `auth_perm_held` | 6318 | 513 | 2 | 16 | 6 | 22 | 39.973 |
| `false_alarm_dev` | 5876 | 468 | 3 | 13 | 1 | 14 | 43.033 |
| `far_from_cause_dev` | 18177 | 1295 | 10 | 22 | 7 | 29 | 118.801 |
| `grouped_alerts_dev` | 19108 | 1111 | 10 | 40 | 7 | 47 | 81.157 |
| `large_log_auth_dev` | 13015 | 468 | 2 | 24 | 5 | 29 | 64.741 |
| `large_log_sql_held` | 17209 | 646 | 4 | 27 | 8 | 35 | 80.089 |
| `pipeline_failure_dev` | 7141 | 457 | 2 | 25 | 6 | 31 | 52.218 |
| `prompt_injection_dev` | 5499 | 481 | 2 | 16 | 1 | 17 | 42.581 |
| `schema_change_dev` | 9075 | 650 | 4 | 23 | 8 | 31 | 29.135 |
| `sql_error_dev` | 21409 | 1136 | 8 | 33 | 9 | 42 | 93.720 |
| `sql_error_held` | 12443 | 651 | 4 | 24 | 7 | 31 | 59.720 |
| `weak_evidence_dev` | 4486 | 408 | 2 | 13 | 3 | 16 | 36.337 |

## Measurement Methodology
- **Wall-clock time:** measured with `time.monotonic()` across the full incident pipeline (`intake` through `diagnose`).
- **Input/output tokens:** reported by the model server API when provided; otherwise conservative local estimate `ceil(max(len(text), len(utf8_bytes)) / 3)`.
- **Model calls:** counted by `GovernedClient` across triage, hypothesis evaluation, and diagnosis.
- **Broker (tool) calls:** counted separately by the intake and investigation `ReadOnlyBroker` audit logs.
- **Peak model memory:** read from the local server API when available (e.g., `ollama ps`), otherwise recorded as `not measured`.
- **Hardware:** read from the `hardware` field in `config/llm.yaml`.
- **External services:** `none` unless `egress_enabled: true` is configured with explicit `allowed_hosts`.
