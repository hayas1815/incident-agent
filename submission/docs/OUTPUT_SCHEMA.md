# Output Schema (`Package`)

Generated automatically from `agent.schemas.Package` via `python -m agent.schema_doc`.
Do not edit by hand; rerun the command after schema changes.

## Top-Level Fields

| Field | Type | Required | Description |
|---|---|---|---|
| `schema_version` | `string` | no | Semantic version string for the Package schema. |
| `incident` | `IncidentSummary` | yes | Incident classification, severity, signals, and first affected component. |
| `investigation` | `InvestigationSummary` | yes | Hypotheses, retrieved masked evidence, causal links, timeline, dependency trace, and loops. |
| `diagnosis` | `Diagnosis` | yes | Symptom, verified root cause (or null), summary, grounded claims, confidence, and missing evidence. |
| `security` | `SecuritySummary` | yes | Prompt-injection flags and total masked secret/PII replacements. |
| `recommendation` | `Recommendation | null` | no | Level 2 recommendation for verified real incidents (status must be PROPOSED_NOT_APPLIED); null for false alarms and weak evidence. |
| `approval_gate` | `ApprovalGate` | no | Human approval gate (always PENDING with empty reviewer fields in Package). |
| `usage` | `UsageRecord` | yes | Model metadata, prompt hashes, seed, config, token counts, tool calls, and wall-clock time. |

## Nested Models

### `AlternativeHypothesisAssessment`

| Field | Type | Required |
|---|---|---|
| `hypothesis_id` | `string` | yes |
| `statement` | `string` | yes |
| `classification` | `'CONFIRMED_CAUSE' | 'PROBABLE_CAUSE' | 'CONTRIBUTING_FACTOR' | 'INSUFFICIENT_EVIDENCE' | 'REJECTED_HYPOTHESIS'` | yes |
| `evidence_ids` | `list[string]` | no |
| `rationale` | `string` | yes |

### `ApprovalGate`

| Field | Type | Required |
|---|---|---|
| `decision` | `'PENDING' | 'approve' | 'reject' | 'request_more_investigation'` | no |
| `reviewer` | `string | null` | no |
| `decided_at` | `string | null` | no |
| `notes` | `string | null` | no |

### `CausalAssessment`

| Field | Type | Required |
|---|---|---|
| `classification` | `'CONFIRMED_CAUSE' | 'PROBABLE_CAUSE' | 'CONTRIBUTING_FACTOR' | 'INSUFFICIENT_EVIDENCE' | 'REJECTED_HYPOTHESIS'` | yes |
| `rationale` | `string` | yes |
| `root_cause_claim_ids` | `list[string]` | no |
| `corroboration` | `list[CorroborationSource]` | no |
| `counterfactual` | `CounterfactualAssessment` | yes |
| `alternative_hypotheses` | `list[AlternativeHypothesisAssessment]` | no |
| `ordering_status` | `'ok' | 'risk' | 'reversed' | 'unknown'` | no |
| `eligible_for_remediation` | `boolean` | no |

### `CausalLink`

| Field | Type | Required |
|---|---|---|
| `cause` | `string` | yes |
| `effect` | `string` | yes |
| `relation` | `string` | yes |
| `evidence_ids` | `list[string]` | yes |

### `Claim`

| Field | Type | Required |
|---|---|---|
| `id` | `string` | yes |
| `statement` | `string` | yes |
| `evidence_ids` | `list[string]` | yes |
| `quote` | `string | null` | no |

### `Confidence`

| Field | Type | Required |
|---|---|---|
| `level` | `'low' | 'medium' | 'high'` | yes |
| `score` | `number` | yes |
| `rationale` | `string` | yes |

### `CorroborationSource`

| Field | Type | Required |
|---|---|---|
| `kind` | `string` | yes |
| `source` | `string` | yes |
| `evidence_ids` | `list[string]` | no |

### `CounterfactualAssessment`

| Field | Type | Required |
|---|---|---|
| `status` | `'SUPPORTED' | 'NOT_TESTABLE' | 'CONTRADICTED'` | yes |
| `basis_claim_ids` | `list[string]` | no |
| `basis_evidence_ids` | `list[string]` | no |
| `rationale` | `string` | yes |

### `DependencyTrace`

| Field | Type | Required |
|---|---|---|
| `upstream` | `list[string]` | no |
| `downstream` | `list[string]` | no |

### `Diagnosis`

| Field | Type | Required |
|---|---|---|
| `symptom` | `string` | yes |
| `root_cause` | `string | null` | no |
| `summary` | `string` | yes |
| `claims` | `list[Claim]` | no |
| `confidence` | `Confidence` | yes |
| `missing_evidence` | `list[string]` | no |
| `causal_assessment` | `CausalAssessment | null` | no |

### `Evidence`

| Field | Type | Required |
|---|---|---|
| `id` | `string` | yes |
| `source` | `string` | yes |
| `kind` | `string` | yes |
| `content` | `string` | yes |
| `timestamp` | `string | null` | no |
| `metadata` | `object` | no |

### `Hypothesis`

| Field | Type | Required |
|---|---|---|
| `id` | `string` | yes |
| `statement` | `string` | yes |
| `status` | `'supported' | 'rejected' | 'open'` | no |
| `supporting_evidence_ids` | `list[string]` | no |
| `refuting_evidence_ids` | `list[string]` | no |
| `cause_kind` | `'change' | 'failure' | 'generic' | null` | no |

### `IncidentSummary`

| Field | Type | Required |
|---|---|---|
| `id` | `string` | yes |
| `title` | `string` | yes |
| `is_real_incident` | `boolean` | yes |
| `failure_domain` | `string` | yes |
| `runner_up_domain` | `string | null` | no |
| `severity` | `'critical' | 'high' | 'medium' | 'low' | 'none' | 'unknown'` | yes |
| `severity_justification` | `string` | yes |
| `first_affected_component` | `string | null` | no |
| `grouped_signal_ids` | `list[string]` | no |
| `signals` | `list[Signal]` | no |

### `InjectionFlag`

| Field | Type | Required |
|---|---|---|
| `evidence_id` | `string` | yes |
| `excerpt` | `string` | yes |
| `reason` | `string` | yes |

### `InvestigationSummary`

| Field | Type | Required |
|---|---|---|
| `hypotheses` | `list[Hypothesis]` | no |
| `evidence` | `list[Evidence]` | no |
| `causal_links` | `list[CausalLink]` | no |
| `timeline` | `list[TimelineEvent]` | no |
| `dependency_trace` | `DependencyTrace` | no |
| `loops` | `list[LoopRecord]` | no |

### `LoopRecord`

| Field | Type | Required |
|---|---|---|
| `from_step` | `string` | yes |
| `to_step` | `string` | yes |
| `reason` | `string` | yes |

### `Recommendation`

| Field | Type | Required |
|---|---|---|
| `id` | `string` | yes |
| `action_type` | `'code' | 'config' | 'infrastructure' | 'permission' | 'data_correction' | 'wait' | 'escalate' | 'other'` | yes |
| `target` | `string` | yes |
| `proposed_change` | `string` | yes |
| `rationale` | `string` | yes |
| `risks` | `list[string]` | yes |
| `impacted_components` | `list[string]` | no |
| `validation_plan` | `string` | yes |
| `rollback` | `string` | yes |
| `evidence_ids` | `list[string]` | yes |
| `status` | `const('PROPOSED_NOT_APPLIED')` | no |

### `SecuritySummary`

| Field | Type | Required |
|---|---|---|
| `injection_flags` | `list[InjectionFlag]` | no |
| `masked_count` | `integer` | no |

### `Signal`

| Field | Type | Required |
|---|---|---|
| `id` | `string` | yes |
| `source` | `string` | yes |
| `kind` | `string` | yes |
| `summary` | `string` | yes |
| `timestamp` | `string | null` | no |
| `metadata` | `object` | no |

### `TimelineEvent`

| Field | Type | Required |
|---|---|---|
| `timestamp` | `string` | yes |
| `description` | `string` | yes |
| `evidence_ids` | `list[string]` | no |

### `UsageRecord`

| Field | Type | Required |
|---|---|---|
| `model` | `string | null` | no |
| `version` | `string | null` | no |
| `prompt_hashes` | `list[string]` | no |
| `seed` | `integer | null` | no |
| `config` | `object` | no |
| `input_tokens` | `integer` | no |
| `output_tokens` | `integer` | no |
| `tool_calls` | `integer` | no |
| `wall_clock_seconds` | `number` | no |

## Validators & Invariants

- All models forbid extra/unknown fields (`extra="forbid"`).
- All datetimes must be timezone-aware and are normalized to UTC.
- `Package.approval_gate.decision` must be `PENDING`; `reviewer`, `decided_at`, and `notes` must be `None`.
- All `investigation.evidence` IDs must be unique.
- Every evidence ID cited by `claims`, `causal_links`, `hypotheses`, `timeline`, and `recommendation` must exist in `investigation.evidence`.
- Every `security.injection_flags[].evidence_id` must exist in `investigation.evidence` or `incident.signals`.
- When `diagnosis.root_cause` is not `None`, `diagnosis.claims` must be non-empty.
- When `recommendation` is not `None`, `diagnosis.root_cause` must not be `None`.
- When `diagnosis.confidence.level` is `high`, `diagnosis.missing_evidence` must be empty.
- When `incident.is_real_incident` is `False`, both `diagnosis.root_cause` and `recommendation` must be `None`.
- A `Hypothesis` with status `supported` requires `supporting_evidence_ids`; status `rejected` requires `refuting_evidence_ids`.
- `Claim` and `CausalLink` require a non-empty `evidence_ids` list.
- `Recommendation.status` can only be `PROPOSED_NOT_APPLIED` and requires non-empty `risks`, `validation_plan`, `rollback`, and `evidence_ids`.
