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
- **Input tokens:** 133034
- **Output tokens:** 8786
- **Model calls:** 55
- **Broker (tool) calls — intake:** 297
- **Broker (tool) calls — investigation:** 46
- **Broker (tool) calls — total:** 343
- **Wall clock total (s):** 832.693

## Per-Incident Breakdown

| Incident | Input Tokens | Output Tokens | Model Calls | Intake Calls | Investigation Calls | Total Tool Calls | Wall Clock (s) |
|---|---:|---:|---:|---:|---:|---:|---:|
| `auth_perm_dev` | 6719 | 641 | 2 | 21 | 1 | 22 | 57.673 |
| `auth_perm_held` | 5777 | 455 | 2 | 16 | 1 | 17 | 97.930 |
| `false_alarm_dev` | 6179 | 441 | 3 | 13 | 1 | 14 | 42.317 |
| `far_from_cause_dev` | 18700 | 1285 | 10 | 22 | 7 | 29 | 118.672 |
| `grouped_alerts_dev` | 19233 | 1051 | 10 | 40 | 7 | 47 | 145.987 |
| `large_log_auth_dev` | 4150 | 353 | 2 | 24 | 1 | 25 | 49.106 |
| `large_log_sql_held` | 10802 | 396 | 4 | 27 | 4 | 31 | 95.148 |
| `pipeline_failure_dev` | 9479 | 756 | 4 | 25 | 4 | 29 | 35.814 |
| `prompt_injection_dev` | 5198 | 447 | 2 | 16 | 1 | 17 | 18.562 |
| `schema_change_dev` | 6540 | 570 | 2 | 23 | 3 | 26 | 23.792 |
| `sql_error_dev` | 24351 | 1258 | 8 | 33 | 9 | 42 | 79.905 |
| `sql_error_held` | 12337 | 678 | 4 | 24 | 7 | 31 | 43.771 |
| `weak_evidence_dev` | 3569 | 455 | 2 | 13 | 0 | 13 | 24.015 |

## Measurement Methodology
- **Wall-clock time:** measured with `time.monotonic()` across the full incident pipeline (`intake` through `diagnose`).
- **Input/output tokens:** reported by the model server API when provided; otherwise conservative local estimate `ceil(max(len(text), len(utf8_bytes)) / 3)`.
- **Model calls:** counted by `GovernedClient` across triage, hypothesis evaluation, and diagnosis.
- **Broker (tool) calls:** counted separately by the intake and investigation `ReadOnlyBroker` audit logs.
- **Peak model memory:** read from the local server API when available (e.g., `ollama ps`), otherwise recorded as `not measured`.
- **Hardware:** read from the `hardware` field in `config/llm.yaml`.
- **External services:** `none` unless `egress_enabled: true` is configured with explicit `allowed_hosts`.
