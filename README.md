# incident-agent

Read-only incident investigation agent skeleton.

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
make run
```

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
