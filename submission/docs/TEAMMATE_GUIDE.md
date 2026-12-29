# Incident Agent — Teammate Guide

**Purpose:** Help every teammate understand what the project does, why it uses each technology, how data flows, where code lives, how to run it, and how to present it for the final Round 2 submission.

## 1. What the project does

The project is an evidence-grounded **incident investigation and remediation recommendation agent** for data platforms.

It accepts an incident bundle containing files such as logs, SQL, configs, audit events, run history, git history, lineage, CSV files, alerts, and past incidents.

It returns:

1. Is it a real incident or false alarm?
2. What failure domain and severity apply?
3. What is the verified root cause?
4. What evidence supports the diagnosis?
5. What remediation is proposed?
6. What risks, validation, and rollback steps apply?
7. Is the agent waiting for a human approval?

The agent **never applies remediation**. Every package ends with:

```json
{
  "recommendation": { "status": "PROPOSED_NOT_APPLIED" },
  "approval_gate": { "decision": "PENDING" }
}
```

False alarms and weak-evidence incidents receive `recommendation: null`.

## 2. End-to-end flow

```text
Incident bundle
  → inventory/read-only intake
  → secrets masked and prompt-injection text flagged
  → evidence ledger
  → dependency graph + timeline
  → generic playbook triage
  → hypothesis generation/evaluation
  → deterministic claim verifier
  → code-assembled root-cause statement
  → confidence rubric
  → deterministic Level 2 recommendation
  → JSON + HTML + Markdown + trace + usage package
  → human approval gate PENDING
```

No step after the package may write or remediate the incident system.

## 3. Why read-only matters

The project must investigate safely. It uses a `ReadOnlyBroker` so tools can only:

- list files,
- read files,
- search files,
- inspect git history,
- query evidence,
- produce evidence records.

It cannot execute shell commands or apply patches. SQL is parsed and inspected, not run against a real database.

## 4. Folder map

| Path | Responsibility |
|---|---|
| `agent/` | Pipeline nodes: intake, triage, investigation, diagnosis, recommendation, package, approval, CLI |
| `broker/` | Read-only broker, call budgets, audit logs, file/git source safety |
| `adapters/` | Convert JSON, YAML, logs, CSV, SQL, text, git, and search blocks into evidence |
| `safety/` | Secret masking and prompt-injection detection |
| `graph/` | Dependency graph, lineage, SQL/task edges, timeline |
| `playbooks/` | Generic failure-domain guidance and recommendation options |
| `llm/` | Ollama/OpenAI-compatible client, schemas, budgets, prompt hashing |
| `render/` | Plain, safe HTML package renderer |
| `ui/` | Local browser review UI |
| `tests/` | Unit, integration, safety, scoring, and rendering tests |
| `outputs/incidents/` | 13 generated sample incident bundles |
| `outputs/runs/` | Latest JSON/HTML/Markdown/trace/usage outputs |
| `docs/` | Design, usage, schemas, bundle format, teammate guide |
| `deliverables/` | Presentation, demo video, submission zip, scripts |
| `submission/` | Final folder structure for upload |

## 5. Core modules explained

### `agent/run.py`

Runs the full pipeline in order and writes outputs. It is the easiest entry point.

```sh
.venv/bin/python -m agent.run outputs/incidents/sql_error_dev --debug
```

### `agent/intake.py`

Discovers and reads the bundle. Files are capped in bytes and calls. Large files are partially read first and deferred to search.

### `agent/ledger.py`

Stores all evidence with IDs such as `E-001`, whole-result masking, timestamps, references, and kinds. It prevents evidence facts from being reused when they are not in the ledger.

### `agent/triage.py`

Uses one structured model call to classify:

- real vs false alarm,
- failure domain,
- severity,
- first affected component,
- grouped signals,
- evidence IDs.

Code validates returned IDs and component names. Invalid or overflowing responses become explicit fallbacks rather than fabricated answers.

### `agent/investigate.py`

Generates generic hypotheses from playbooks, ranks evidence, performs bounded searches, evaluates hypotheses, and widens retrieval once if needed.

It includes:

- change-candidate windows,
- git-path retrieval,
- upstream/dependency tracing,
- hypothesis discrimination,
- missing-evidence detection,
- broker audit trace.

### `agent/verifier.py`

Checks diagnosis claims deterministically:

- evidence ID exists,
- quote is verbatim,
- quote is specific enough,
- claim and quote have distinctive overlap,
- injection-flagged evidence is rejected,
- ordering/timestamp risks are recorded,
- root-cause scope is respected.

It does **not** use the model to validate evidence grounding.

### `agent/diagnose.py`

Builds claims and the root-cause statement by code. The model may suggest concise wording, but code claims and final assembly still need verified evidence.

### `agent/recommend.py`

Generates the Level 2 proposal only for real incidents with a verified root cause.

It chooses a generic recommendation by failure domain:

- SQL: revert/guard and bounded replay,
- IAM: restore minimum access under change control,
- config: stage/revert the limiting config,
- pipeline: restore prior aggregation/resource behavior,
- dependency: restore route/retry in canary,
- data contract: correct/quarantine bounded source data,
- unknown: escalate and gather evidence.

Each recommendation includes:

- target,
- proposed change,
- rationale,
- risks,
- impacted components,
- validation plan,
- rollback,
- evidence IDs,
- `PROPOSED_NOT_APPLIED` status.

### `agent/approval.py`

Writes a separate `approval.json` decision record. It does not alter `package.json`, evidence, source, or infrastructure.

### `agent/level2_cli.py`

Beginner-friendly commands:

```sh
python -m agent.level2_cli run <bundle>
python -m agent.level2_cli list
python -m agent.level2_cli explain <package.json>
python -m agent.level2_cli review <package.json> approve|reject|request_more_investigation --reviewer "Name"
```

### `ui/level2_server.py`

Local browser UI on `127.0.0.1:8787`. It shows packages and writes human review records only.

## 6. Technology choices and why

| Technology | Why used |
|---|---|
| Python 3.11 | Clear type/Pydantic tooling and broad hackathon environment compatibility |
| Pydantic | Strict JSON schemas, fail-fast validation, no unexpected fields |
| Ollama + qwen3.5:4b | Local, repeatable, no external API dependency in default mode |
| SQLGlot | Parse SQL safely and extract lineage without executing database queries |
| NetworkX | Dependency graph traversal, upstream/downstream chains, shared ancestors |
| Jinja2 | Self-contained plain HTML, autoescape, no JavaScript |
| PyYAML | Safe YAML loading for playbooks/config |
| pytest | Automated suite covering safety, pipeline, rendering, schema, and Level 2; run with `make test` on supported Python 3.11/3.12 |
| Git CLI / read-only source | Inspect commit history without mutating the repository |

## 7. Safety guarantees

- Read-only evidence ingestion.
- Secret masking before model prompts and package output.
- Prompt-injection text is marked untrusted and cannot support hypotheses.
- No incident-ID lookup table or exact-answer special case.
- No model-supplied evidence ID/quote can pass without ledger verification.
- False alarms do not receive a root cause or recommendation.
- Weak evidence remains low-confidence and unresolved.
- Recommendation is always `PROPOSED_NOT_APPLIED`.
- Package gate is always `PENDING`.
- Review decisions are separate records; no action is applied.

## 8. Package files

For each run, `outputs/runs/<scenario>/` contains:

| File | Meaning |
|---|---|
| `package.json` | Machine-readable final package |
| `package.html` | Human-readable, autoescaped view |
| `trace.json` | Investigation steps and verification details |
| `reasoning.md` | Plain summary |
| `usage.json` | Model/version/tokens/tool calls/wall time |

## 9. How to run from a clean machine

```sh
git clone https://github.com/hayas1815/incident-agent.git
cd incident-agent
make setup
ollama pull qwen3.5:4b
ollama serve
make check-model
make test
make run INCIDENT=outputs/incidents/sql_error_dev
```

Open:

```text
outputs/runs/sql_error_dev/package.html
```

Run all 13:

```sh
make demo-all
```

Run browser UI:

```sh
make level2-ui
```

Open `http://127.0.0.1:8787`.

## 10. Live demo script

1. Start Ollama and open the browser UI.
2. Run `sql_error_dev`.
3. Explain that evidence is masked and traced.
4. Show triage and investigation trace.
5. Show the verified root-cause statement.
6. Show the proposal: target, risks, validation, rollback.
7. Explicitly show `PROPOSED_NOT_APPLIED` and `PENDING`.
8. Record an approval/rejection/reopen decision using the CLI or UI.
9. Explain that no system change occurred.
10. Run a false-alarm scenario and show that no recommendation is generated.

## 10b. Reproduce the reported scores

For a fresh local run, `tests.tools.score_runs` scores packages under `outputs/runs/`. The
submitted 13 packages are stored under `Generated_Outputs/` in the final ZIP. The presentation
reports those packaged outputs and calls out their known errors; the score is not causal accuracy.

```sh
.venv/bin/python -m tests.tools.score_runs
```

It prints per-scenario check counts, root-cause/verification consistency, gate status,
and writes `outputs/final_stats.json` and `outputs/score_final.txt`.

## 11. Teammate assignment guide

### Person 1 — Demo flow

Own live run, browser UI, false-alarm example, approval gate explanation.

### Person 2 — Technical architecture

Explain broker, evidence ledger, graph, verifier, and recommendation builder.

### Person 3 — Safety and trust

Explain masking, injection handling, read-only controls, evidence grounding, PENDING gate.

### Person 4 — Scores and results

Present 178/180 dev and 53/54 held-out package checks; the stricter root-cause/component check passes 8/10 dev and 2/3 held-out. Explicitly disclose the wrong `schema_change_dev` root cause and the two incorrect component labels; do not call these scorer checks causal accuracy. The full pytest suite was not re-run in the packaging environment.

## 12. Submission artifacts

- `deliverables/Team_EiGen_Presentation.pdf`
- `deliverables/Team_EiGen_Presentation.pptx`
- `deliverables/Team_EiGen_Final_Demo.mp4`
- `deliverables/Team_EiGen_Final_Submission.zip` complete submission archive (13 package sets under `Generated_Outputs/`)
- `docs/Technical_Design_Document.pdf`
- `docs/USAGE_DECLARATION.md`
- `docs/LEVEL2_DESIGN.md`

## 13. Honest limitations

- The 4B model can be conservative on complex/multi-hop cases.
- Confidence is evidence-grounded, not a guarantee of real-world correctness.
- The recommender proposes generic remediation; it does not execute or approve changes.
- Human reviewers must validate production-specific impact before implementation.
- The held-out split is small; published scores must not be presented as universal claims.
