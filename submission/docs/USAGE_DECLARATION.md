# Usage Declaration

## Model & Configuration
- **Model name:** qwen3.5:4b
- **Model version / digest:** qwen3.5:4b@7f3251fa6878a78a
- **Temperature:** 0.0
- **Seed:** 0
- **Hardware:** not specified
- **Peak model memory:** not measured
- **Prompt template hashes:** `608a517bd147b1fb171da51514eb1f678cffb0dd2f43dbcdaf5fed80f8752711`, `85b117d53bbb8386f8a352a27efebdac36e13379f122f1735e7c51b85d146187`, `eaa7e131cb9615936a5f962a52e6e315242d305d4298a11c74823a540c66fc03`, `edb02b0083eb21c9f041ba207bd134a4eb8b0b381199eda025a47a833824b17b`

## External Services
- **None** (egress was disabled for all runs; local/offline execution only).

## Totals
- **Incidents:** 4
- **Input tokens:** 56033
- **Output tokens:** 3675
- **Model calls:** 24
- **Broker (tool) calls — intake:** 99
- **Broker (tool) calls — investigation:** 22
- **Broker (tool) calls — total:** 121
- **Wall clock total (s):** 155.936

## Per-Incident Breakdown

| Incident | Input Tokens | Output Tokens | Model Calls | Intake Calls | Investigation Calls | Total Tool Calls | Wall Clock (s) |
|---|---:|---:|---:|---:|---:|---:|---:|
| `auth_perm_dev` | 6349 | 661 | 2 | 21 | 1 | 22 | 28.480 |
| `far_from_cause_dev` | 17349 | 1064 | 10 | 22 | 7 | 29 | 46.809 |
| `schema_change_dev` | 8231 | 714 | 4 | 23 | 5 | 28 | 29.681 |
| `sql_error_dev` | 24104 | 1236 | 8 | 33 | 9 | 42 | 50.965 |

## Measurement Methodology
- **Wall-clock time:** measured with `time.monotonic()` across the full incident pipeline (`intake` through `diagnose`).
- **Input/output tokens:** reported by the model server API when provided; otherwise conservative local estimate `ceil(max(len(text), len(utf8_bytes)) / 3)`.
- **Model calls:** counted by `GovernedClient` across triage, hypothesis evaluation, and diagnosis.
- **Broker (tool) calls:** counted separately by the intake and investigation `ReadOnlyBroker` audit logs.
- **Peak model memory:** read from the local server API when available (e.g., `ollama ps`), otherwise recorded as `not measured`.
- **Hardware:** read from the `hardware` field in `config/llm.yaml`.
- **External services:** `none` unless `egress_enabled: true` is configured with explicit `allowed_hosts`.
