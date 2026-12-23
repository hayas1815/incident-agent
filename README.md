# incident-agent

Read-only incident investigation agent skeleton.

**Supported Python versions:** 3.11 and 3.12 (tested on 3.11.18 in this environment).

## Layout

- `agent/` — Agent orchestration
- `adapters/` — Read-only system adapters
- `broker/` — Sole data-access broker
- `safety/` — Redaction, injection, and safety checks
- `playbooks/` — Investigation playbooks
- `graph/` — Dependency and evidence graph utilities
- `render/` — Approval package rendering
- `tests/` — Test suite (`tests/expected/` holds scoring-only expected answers)
- `docs/` — Project documentation and rules (`docs/RULES.MD`)

## Commands

```sh
make setup
make test
make check-model
make run INCIDENT=outputs/incidents/sql_error_dev
```

## Verification Note

The deterministic claim verifier (`agent/verifier.py`) checks **evidence grounding**, not logical entailment: it verifies that cited evidence IDs exist, quotes appear verbatim with sufficient specificity, claims share at least one distinctive token with their quotes, evidence is not injection-flagged, time spans are checked for ordering risks, and causal links follow dependency-graph direction.

## LLM Configuration (`config/llm.yaml`)

No API keys are stored in configuration files or manifests.

### Example 1: Local Ollama (default, 16 GB machine)

```yaml
provider: ollama
model: "qwen3.5:4b"
base_url: "http://127.0.0.1:11434"
num_ctx: 8192
num_predict: 1024
triage_context_token_budget: 5000
seed: 0
timeout_seconds: 120
think: false
api_key_env: null
egress_enabled: false
allowed_hosts: []
```

### Example 2: Evaluator-provided OpenAI-compatible endpoint

```yaml
provider: openai_compatible
model: "your-model-name"
base_url: "https://llm.evaluator.example"
num_ctx: 8192
num_predict: 1024
triage_context_token_budget: 5000
seed: 0
timeout_seconds: 120
api_key_env: "EVALUATOR_LLM_API_KEY"
egress_enabled: true
allowed_hosts:
  - "llm.evaluator.example"
```
