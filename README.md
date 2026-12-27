# incident-agent

**Team EiGen** — Karthika I, Keerthanadevi Murugan, Deepan Ananda Kumar A, Hayagreevan K  
IITM FedEx SMART Center Hackathon · SHAASTRA 2027 Self-Healing Platform · Level 1 + Level 2 submission  
Repository: https://github.com/hayas1815/incident-agent

## Submission Deliverables

- **Technical design document (3 pages):** `docs/Technical_Design_Document.pdf` / `docs/DESIGN_DOC.md`
- **Usage declaration:** `docs/USAGE_DECLARATION.md`
- **Approval packages, reasoning traces, usage reports (all 13 scenarios):** `submission/generated_outputs/<scenario>/` (`package.json`, `package.html`, `trace.json`, `reasoning.md`, `usage.json`)
- **Sample incident inputs (no expected answers):** `submission/sample_incidents.zip`
- **Presentation (PDF + PPTX):** `submission/docs/Team_EiGen_Presentation.pdf` / `.pptx`
- **Demonstration video (primary Pass 3):** `deliverables/Team_EiGen_Final_Demo.mp4`
- **Preserved Round 2 demo:** `deliverables/Team_EiGen_Demo.mp4`
- **Teammate/project guide:** `docs/TEAMMATE_GUIDE.md`
- **Full submission summary:** `submission/README_SUBMISSION.md`
- **Pass 3 audit, plan, operations runbook, and readiness report:** `docs/PASS3_ARCHITECTURE_AUDIT.md`, `docs/PASS3_IMPLEMENTATION_PLAN.md`, `docs/OPERATIONS.md`, `docs/FINAL_10_10_READINESS_REPORT.md`

## Overview

`incident-agent` is a read-only, evidence-grounded Level 1 + Level 2 incident investigation and
remediation-proposal agent. It ingests incident bundles solely through a `ReadOnlyBroker`,
masks secrets and personal data before any model call or output, flags prompt-injection attempts
as untrusted data, constructs a deterministic dependency graph and timeline, evaluates playbook
hypotheses, verifies claims against verbatim ledger quotes, and produces a human-readable approval
package. When a real incident has a verified root cause classified as `CONFIRMED_CAUSE`,
deterministic code adds a recommendation with `status = "PROPOSED_NOT_APPLIED"`; every package still ends at
`approval_gate.decision = "PENDING"`, and false alarms or unverified cases receive
`recommendation = null`.

The Pass 3 hardening adds explicit causal classification (`CONFIRMED_CAUSE`, `PROBABLE_CAUSE`, `CONTRIBUTING_FACTOR`, `INSUFFICIENT_EVIDENCE`, `REJECTED_HYPOTHESIS`), evidence provenance and a hash-chained ledger, deterministic replay envelopes and run manifests, hash-chained approval records, browser CSRF/Origin/Host protections, and an independent 108-scenario benchmark generator. Only a `CONFIRMED_CAUSE` is eligible for a remediation recommendation.

## System Requirements

- Python **3.11** or **3.12** (tested on Python 3.11.18 on macOS)
- `git` CLI available on `PATH` (for read-only repository history inspection)
- Local LLM server (default: Ollama on `127.0.0.1:11434`, 16 GB RAM recommended for `qwen3.5:4b`) **or** an approved OpenAI-compatible HTTP endpoint

## Software Dependencies

- `pydantic` — strict schema validation (`extra="forbid"`, UTC timestamps)
- `sqlglot` — fail-closed SQL read-only AST guard and lineage extraction
- `networkx` — dependency graph traversal and blast-radius analysis
- `jinja2` — autoescaped plain-HTML rendering (no JavaScript, no `|safe`)
- `PyYAML` — `yaml.safe_load` only for config and playbook loading
- `tzdata` — IANA timezone resolution for optional manifest hints
- `pytest` (dev) — automated test suite

## Installation

```sh
make setup
make test
```

`make setup` defaults to `python3.11`; if that binary is not on `PATH`, run
`make setup PYTHON=python3.12` (or another installed Python 3.11+).

## Environment and Model Configuration

Configuration lives in `config/llm.yaml` (no secrets are ever committed).
API keys are supplied exclusively through environment variables named by `api_key_env`.

- **Local Ollama (default):** `provider: ollama`, `model: "qwen3.5:4b"`, `base_url: "http://127.0.0.1:11434"`, `egress_enabled: false`.
- **OpenAI-compatible endpoint:** set `provider: openai_compatible`, `base_url`, `model`, `api_key_env`, `egress_enabled: true`, and explicit `allowed_hosts`.
- **Hardware metadata:** set `hardware` in `config/llm.yaml` for usage declarations.

## Incident Input Format

Bundles follow `docs/BUNDLE_FORMAT.md` (optional `manifest.json`, `signal.json` or
`alerts/*.json`, `logs/`, `configs/`, `metadata/`, `changes/`, `audit/`, `git/`, `data/`,
and `past_incidents/`). Folder names are hints only; adapters sniff content generically.

## Execution Instructions

Generate the sample incident bundles once, then run one:

```sh
make samples
make run INCIDENT=outputs/incidents/sql_error_dev
```

Or invoke directly with optional debug dump:

```sh
.venv/bin/python -m agent.run outputs/incidents/sql_error_dev --debug
```

Generate schema docs, usage declaration, and submission bundle:

```sh
.venv/bin/python -m agent.schema_doc
.venv/bin/python -m agent.usage_declaration outputs/runs --out docs/USAGE_DECLARATION.md
make submission
```

## Expected Output Format

Each run writes `outputs/runs/<name>/`:
- `package.json` — validated Level 1 + Level 2 `Package` (see `docs/OUTPUT_SCHEMA.md` and `docs/package.schema.json`)
- `package.html` — plain, self-contained, autoescaped HTML view (summary first, expandable `<details>`, no JavaScript)
- `trace.json` — investigation trace, broker audit log, verification report, and closing diagnosis/confidence/missing-evidence entries
- `usage.json` — model, tokens, tool calls by source/phase, wall clock, hardware, memory, prompt hashes
- `reasoning.md` — concise Markdown report mirroring the HTML sections
- `run_manifest.json` — deterministic replay conditions and model manifest
- `integrity.json` — evidence-chain verification plus package/run-manifest hashes

## Sample Incident Execution

```sh
make samples
make demo-all
.venv/bin/python -m tests.tools.score_report --dev-only --config config/llm.yaml
.venv/bin/python -m tests.tools.score_runs      # score the stored outputs/runs packages
```

## How to Add a Failure Class

See `docs/ADD_A_FAILURE_CLASS.md`. Add a YAML file under `playbooks/` (under 40 lines,
generic guidance only); triage picks up the new `class_id` dynamically at load time with
no code changes.

## Round 2 / Level 2 Review

Run an incident and get a recommendation package:

```sh
make run INCIDENT=outputs/incidents/sql_error_dev
.venv/bin/python -m agent.level2_cli explain outputs/runs/sql_error_dev/package.json
```

Open the local browser review UI:

```sh
make level2-ui
# Open http://127.0.0.1:8787
```

Record a human review without applying changes:

```sh
.venv/bin/python -m agent.level2_cli review outputs/runs/sql_error_dev/package.json approve --reviewer "Your Name" --notes "Validated in staging"
```

The CLI records `approval.json` (latest verified view) and appends each decision to
the hash-chained `approval_log.jsonl` beside the package, binding it to the exact
package bytes. The browser review UI requires a same-origin `Host`/`Origin` (or
`Referer`) and a per-process CSRF token, and sends CSP, `nosniff`,
`X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, and `Cache-Control: no-store`
headers. The live pipeline always writes
`approval_gate.decision = "PENDING"`; the project never executes a proposed change.

- The deterministic claim verifier (`agent/verifier.py`) checks **evidence grounding** (ID existence, verbatim quote match, quote specificity, distinctive token overlap, injection flags, span ordering, and graph path direction), **not logical entailment**.
- Development (`dev`) scenario results are partly tuned during engineering; the `held-out` split is small (3 scenarios) and is reported separately without tuning.
- Small local models (4B class) can conservatively return `inconclusive` on multi-hop investigations; code-built claims and wording guards ensure outputs never invent evidence or quotes.
- Real incidents receive deterministic, evidence-grounded remediation proposals (`PROPOSED_NOT_APPLIED`) with risks, validation and rollback only when the deterministic verifier classifies the cause as `CONFIRMED_CAUSE` (sufficient corroboration and no ordering contradiction). `PROBABLE_CAUSE`, `CONTRIBUTING_FACTOR`, `INSUFFICIENT_EVIDENCE`, `REJECTED_HYPOTHESIS`, false alarms, and weak evidence receive `recommendation: null`. No package leaves the human approval gate (`PENDING`); review decisions are written separately to `approval.json`/`approval_log.jsonl` and never applied.

## Pass 3 Verification Commands

```sh
.venv/bin/pytest -q
.venv/bin/python -m tests.tools.check_scenarios
.venv/bin/python -m tests.tools.secret_scan
.venv/bin/python -m tests.benchmark.runner --check
.venv/bin/python -m tests.benchmark.runner --run-model \
  --report-json outputs/benchmark/benchmark_report.json \
  --report-md outputs/benchmark/benchmark_report.md
```

`--check` validates all 108 generated scenarios without a model. `--run-model`
executes the real model on the selected subset (or all 108) and records exact
counts, checks, classifications, and wall times. See `docs/OPERATIONS.md` for
failure modes and recovery, and `docs/FINAL_10_10_READINESS_REPORT.md` for the
honest weighted readiness assessment.
