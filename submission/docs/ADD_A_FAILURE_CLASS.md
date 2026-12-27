# Adding a Failure Class

Follow these steps to add a new failure class without changing core agent logic.

## 1. Create a Playbook YAML

Add `playbooks/<class_id>.yaml` (under 40 lines, generic engineering knowledge only — **never** include scenario IDs, table names, job names, or expected quotes).

Required fields: `class_id`, `version`, `description`, `typical_symptoms`,
`hypothesis_templates`, `evidence_checklist` (`source` matching `^[a-z_]{2,30}$`,
`purpose`, optional `search_terms`), `confirm_if`, `reject_if`,
`recommendation_options`. Optional: `commonly_confused_with` (up to 2 items of
`{class_id, how_to_tell_apart}`).

```yaml
class_id: tls_certificate_expiry
version: "1.0"
description: Internal or external TLS certificate expired or failed chain validation.
typical_symptoms:
  - Clients fail handshake with certificate verification errors
hypothesis_templates:
  - "A leaf or intermediate certificate served by {component} expired"
evidence_checklist:
  - source: logs
    purpose: Find TLS handshake verification error details
  - source: config
    purpose: Inspect certificate rotation schedule and issuer settings
confirm_if:
  - Handshake errors align with a certificate validity expiration timestamp
reject_if:
  - Certificate validity window covers the entire failure period
recommendation_options:
  - Rotate the expired certificate under human approval
```

## 2. Optional: Add an Adapter

If the class introduces a new structured file format, add a pure adapter under
`adapters/` and register it in `adapters/__init__.py`.

## 3. Add a Synthetic Scenario & Expected File

1. Add a deterministic builder in `tests/incident_factory/scenarios.py`.
2. Add its scoring ground truth in `tests/expected/<id>.json`.

## 4. Validate

```sh
python -m tests.tools.check_scenarios <id>
make test
```
