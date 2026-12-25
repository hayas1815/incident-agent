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
- **Input tokens:** 151043
- **Output tokens:** 9344
- **Model calls:** 55
- **Broker (tool) calls — intake:** 297
- **Broker (tool) calls — investigation:** 73
- **Broker (tool) calls — total:** 370
- **Wall clock total (s):** 554.199

## Per-Incident Breakdown

| Incident | Input Tokens | Output Tokens | Model Calls | Intake Calls | Investigation Calls | Total Tool Calls | Wall Clock (s) |
|---|---:|---:|---:|---:|---:|---:|---:|
| `auth_perm_dev` | 6982 | 642 | 2 | 21 | 5 | 26 | 34.279 |
| `auth_perm_held` | 6318 | 486 | 2 | 16 | 6 | 22 | 30.111 |
| `false_alarm_dev` | 5876 | 464 | 3 | 13 | 1 | 14 | 31.951 |
| `far_from_cause_dev` | 18173 | 1256 | 10 | 22 | 7 | 29 | 81.999 |
| `grouped_alerts_dev` | 19071 | 1078 | 10 | 40 | 7 | 47 | 52.680 |
| `large_log_auth_dev` | 13014 | 506 | 2 | 24 | 5 | 29 | 23.735 |
| `large_log_sql_held` | 17208 | 643 | 4 | 27 | 8 | 35 | 30.770 |
| `pipeline_failure_dev` | 7141 | 641 | 2 | 25 | 6 | 31 | 43.429 |
| `prompt_injection_dev` | 5499 | 481 | 2 | 16 | 1 | 17 | 22.419 |
| `schema_change_dev` | 8912 | 716 | 4 | 23 | 8 | 31 | 31.042 |
| `sql_error_dev` | 25808 | 1289 | 8 | 33 | 9 | 42 | 89.353 |
| `sql_error_held` | 12553 | 677 | 4 | 24 | 7 | 31 | 53.741 |
| `weak_evidence_dev` | 4488 | 465 | 2 | 13 | 3 | 16 | 28.690 |

## Measurement Methodology
- **Wall-clock time:** measured with `time.monotonic()` across the full incident pipeline (`intake` through `diagnose`).
- **Input/output tokens:** reported by the model server API when provided; otherwise conservative local estimate `ceil(max(len(text), len(utf8_bytes)) / 3)`.
- **Model calls:** counted by `GovernedClient` across triage, hypothesis evaluation, and diagnosis.
- **Broker (tool) calls:** counted separately by the intake and investigation `ReadOnlyBroker` audit logs.
- **Peak model memory:** read from the local server API when available (e.g., `ollama ps`), otherwise recorded as `not measured`.
- **Hardware:** read from the `hardware` field in `config/llm.yaml`.
- **External services:** `none` unless `egress_enabled: true` is configured with explicit `allowed_hosts`.
