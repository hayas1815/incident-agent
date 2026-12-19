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
make run
```
