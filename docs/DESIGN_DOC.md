# Incident Intelligence Agent: Technical Design Document

**Team EiGen · IITM FedEx SMART Center Hackathon (SHAASTRA 2027, Self-Healing Platform) · Level 1 + Level 2 submission**  
Karthika I, Keerthanadevi Murugan, Deepan Ananda Kumar A, Hayagreevan K · github.com/hayas1815/incident-agent

*(A PDF version of the submission narrative, `Technical_Design_Document.pdf`, is included in `docs/`. This Markdown file is the authoritative up-to-date source including Pass 3 hardening details.)*

## 1. Purpose, scope and design principle

The agent takes one abnormal signal plus a bundle of platform evidence (logs, run history, configuration,
audit events, lineage, git history, past incidents). It decides whether the signal is a real incident,
classifies it, investigates competing hypotheses with read-only tools, and emits a diagnosis with a causal
chain, a computed confidence and a list of missing evidence, as JSON, a plain HTML page and a reasoning
trace. Both levels are implemented: Level 1 detection/diagnosis and Level 2 deterministic recommendation
and human approval. A recommendation is evidence-grounded but never applied; the approval gate remains
PENDING and human review decisions are stored separately.

Design principle: **code decides what is looked at and what is accepted; the model judges and words.**
Concretely: (a) the model never chooses a tool, path, query or commit; (b) every claim passes a deterministic
verifier that checks a verbatim quote against retrieved evidence; (c) confidence is computed from a rubric,
never stated by the model; (d) all evidence text is untrusted data. This keeps a small local model usable
and makes every conclusion checkable.

## 2. System architecture

```
Incident bundle (files, logs, git, SQLite)
  → 1 Safe intake (read-only broker)
  → 2 Sanitise (mask + injection scan)
  → 3 Evidence ledger (IDs, provenance/hash chain, graph, timeline)
  → 4 Triage (1 model call + checks)
  → 5 Investigate (hypotheses, gather)
  → 6 Diagnose (claims built by code)
  → 7 Verify (quotes, order, graph, causal classification)
  → 8 Confidence (rubric, no model)
  → 9 Package (JSON + plain HTML)
  → 10 Recommend (deterministic; only CONFIRMED_CAUSE; PROPOSED_NOT_APPLIED)
  → Human gate (decision PENDING; separate hash-chained approval log)
  → Audit artifacts (trace, usage, run manifest, integrity, reasoning)
```

`GovernedClient` (egress guard, budgets, structured output, usage meter) wraps every model call; default
model: local `qwen3.5:4b` via Ollama.

| Package | Role |
| --- | --- |
| `broker/` | The only door to investigated systems. Four read verbs (`list`, `read`, `search`, `query`); SQL guard (sqlglot, SELECT only, fails closed); hardened read-only git source; every call audited with masked arguments. |
| `safety/` | Whole-text masking of secrets and personal data (before chunking), untrusted-data envelope, heuristic injection scanner (flags only). |
| `adapters/`, `agent/ledger.py` | Content-sniffing parsers (log, JSON/JSONL, CSV, config, git, text) plus structural semantics helpers (no error-string lookup tables) feeding an append-only evidence ledger with stable IDs (`E-001`...), per-entry provenance fields, and a SHA-256 hash chain. |
| `graph/` | Dependency graph (lineage JSON, SQL, task order) and timeline with chunk spans, timezone caveats and change candidates. |
| `agent/` | triage, investigate, diagnose, verifier (deterministic causal assessment), confidence, package, recommendation, hash-chained approval, trace, run (CLI), intake (files/git/bounded SQLite schema), context builder, playbook loader. |
| `llm/`, `render/`, `ui/` | Governed model client (Ollama and OpenAI-compatible adapters, replay model); plain HTML renderer (autoescaped, no JavaScript); local review UI and CLI for Level 2 approval records. |

## 3. Agentic workflow and orchestration

- **Intake (code).** Inventory of the bundle through the broker; breadth-first ingestion up to 64 KiB per
  file and 1 MiB in total plus the 30 most recent commits (`log -p`). SQLite databases (`.sqlite`,
  `.sqlite3`, `.db`) are opened read-only (`mode=ro`, `PRAGMA query_only=ON`) under path confinement,
  DB/table caps, and byte limits; bounded table lists and DDL schema become evidence, and the same
  constrained sources are registered with the investigation broker. No sidecar journal/WAL files are
  created. Larger files and capped SQLite items are deferred and stay reachable by literal search or
  paged read. Unsupported or binary files are listed with a reason, never silently dropped.
- **Triage (one model call).** Real incident or false alarm, failure class, severity with justification,
  first affected component. The class field is an enum built from the loaded playbooks. Code supplies facts:
  signal grouping by shared upstream with error or change evidence, and first-failure candidates ranked by
  earliest anomaly in the dependency neighbourhood. Overrides: a false-alarm verdict or a severity that
  rests only on injection-flagged evidence is reversed; unsupported SLA claims are noted.
- **Investigate (code-led).** Up to 5 hypotheses are built by code from change candidates before the first
  failure, upstream components with anomalies, playbook templates and run-history differences. A fixed
  catalogue of read-only gathers (git show/diff, literal search on grounded identifiers, paged reads,
  run-history reads) runs through the broker; empty results are recorded as citable evidence. One small
  model call per hypothesis returns supports / refutes / inconclusive with an evidence ID and verbatim
  quote, which code validates. A transparent score ranks hypotheses; competing ones are kept only with
  disjoint evidence. At most one widening loop (older commits, one more upstream hop); every loop is
  recorded.
- **Diagnose and verify.** Root-cause claims are assembled by code from validated quotes (including a
  removed/added diff-line pair from the culprit commit). The model only words the symptom, root cause and
  link sentences; wording is rejected if it is a generic template or invents identifiers. The verifier
  removes any claim that fails. Code then deterministically computes a `CausalAssessment` from the
  verified claims, links, evidence kinds/sources, ordering checks, injection flags, and alternative
  hypotheses: one of `CONFIRMED_CAUSE`, `PROBABLE_CAUSE`, `CONTRIBUTING_FACTOR`,
  `INSUFFICIENT_EVIDENCE`, or `REJECTED_HYPOTHESIS`, with a counterfactual status (`SUPPORTED`,
  `NOT_TESTABLE`, `CONTRADICTED`), corroboration sources, ordering status, and per-hypothesis
  classifications. `CONFIRMED_CAUSE` requires a verified non-absence causal change/outcome claim pair,
  absence of an ordering contradiction, and independent corroboration across at least two evidence
  kinds/sources; absence-only and single-kind support cannot confirm. `INSUFFICIENT_EVIDENCE` and
  `REJECTED_HYPOTHESIS` clear the root cause; weak cases keep low confidence and a code-built
  missing-evidence list. The model never chooses the classification.
- **Level 2 recommendation and gate.** Only a real incident whose deterministic assessment is
  `CONFIRMED_CAUSE` (`eligible_for_remediation = true`) and that has verified evidence IDs receives a
  deterministic recommendation (`PROPOSED_NOT_APPLIED`) with target, action type, proposed change,
  rationale, risks, impacted components, validation plan, rollback and evidence IDs. `PROBABLE_CAUSE`,
  `CONTRIBUTING_FACTOR`, `INSUFFICIENT_EVIDENCE`, `REJECTED_HYPOTHESIS`, false alarms and unverified/weak
  cases receive `recommendation: null`. Package validation rejects an ineligible recommendation. Every
  package keeps `approval_gate.decision = "PENDING"`; CLI and browser review actions append a separate
  hash-chained decision record (`approval_log.jsonl` plus latest mirrored `approval.json`) bound to the
  exact package bytes and never mutate the package or any system.
- **Budgets.** 900 s per incident, 10 investigation model calls, 40 broker calls, per-call token and context
  checks. Budget exhaustion yields a partial, low-confidence package with the reason, never an exception.

## 4. Investigation framework and playbooks

Each failure class is a YAML playbook (description, typical symptoms, hypothesis templates with a
`{component}` placeholder, an evidence checklist by source type, confirm/reject criteria, confusable
classes, recommendation options for Level 2). The nine classes of the problem statement plus a
`generic_fallback` (first anomaly, what changed before it, what is upstream, compare with a healthy run) are
provided. The model picks the class from the playbook descriptions; there is no keyword-to-class table
anywhere. A class outside the list is reported as `other:<label>` and investigated with the generic fallback.
Playbooks contain no incident strings; tests fail if any scenario name or expected quote appears in
`playbooks/` or in the agent code.

## 5. Data sources and tool integrations

Input format (documented in `docs/BUNDLE_FORMAT.md`): a folder with any mix of files. Optional
`manifest.json` (a timezone hint only), signals as `signal.json`, `alerts/*.json`, `ticket.md` or
`signal.txt` with tolerant key mapping; logs, JSON, JSONL, CSV, YAML/INI/.env, SQLite databases (queried
read-only), git repositories, lineage metadata, audit logs and past incidents. Folder names are hints;
adapters sniff content. Each adapter is a pure function pair, `score(text)` and `parse(result)`, so a new
source type is one small file. The broker is the single integration point: new live sources (for example an
HTTP GET source or a cloud log reader) implement the same read-only interface. This submission ships file,
SQLite and git sources; live cloud connectors are future work.

## 6. Evidence retrieval and correlation

- **Evidence ledger:** append-only, masked text stored un-neutralised so quotes can be verified;
  deterministic IDs; duplicates merged; empty results recorded. Each entry carries provenance metadata
  (retrieval source/reference/timestamp, extraction method, adapter name/version, `content_sha256` of the
  masked stored content, `entry_index`, `previous_hash`, `entry_hash`) forming a verifiable hash chain.
  `verify_ledger_integrity()` detects content, metadata, provenance-removal, reordering, or chain tampering.
- **Dependency graph:** edge A→B means B depends on A. Built only from ingested evidence; SQL parsed from
  context and added lines of diffs (never removed lines); ambiguous names are never merged; node names are
  validated; warnings (for example truncated lineage) feed missing evidence. Used for upstream and
  downstream trace, blast radius, grouping and first-failure candidates.
- **Timeline:** events carry the time span of their chunk; ordering caveats flag overlapping spans and mixed
  timezone bases. Timestamps without a zone are assumed UTC and flagged; an opt-in manifest hint applies one
  declared zone and the caveat says so. A wider change window is used when the basis is uncertain.
- **Correlation:** symptom and cause are separate statements; a causal link is kept only if its evidence is
  verified, its order is consistent (or risk is recorded) and a dependency path exists in the graph,
  otherwise it is marked unverified.

## 7. Adding a new failure class (no agent code change)

1. Add one YAML file under `playbooks/` (documented in `docs/ADD_A_FAILURE_CLASS.md`). The loader validates it
   strictly and the triage enum updates automatically.
2. If a new evidence type is needed, add one adapter (`score`, `parse`).
3. Add a synthetic scenario and expected file to the test factory, then run the scenario checker and the
   test suite. A test proves that a new playbook placed in a temporary directory becomes selectable without
   code changes.

## 8. Security controls and operational guardrails

| Risk | Control |
| --- | --- |
| Writes to investigated systems | Only four read verbs exist; unknown verbs and arguments are blocked before any source is touched and logged; SQL parsed and restricted to SELECT; git run with a cleared environment, flag allowlists and no-pager/no-textconv/no-fsmonitor options (canary tests plant repository config that would run programs); the model is never offered a write tool. |
| Prompt injection | All evidence reaches the model inside an untrusted-data envelope that cannot be broken out of; injection heuristics flag suspicious text in the package; no tool call, path or query is ever built from model text; flagged evidence cannot support a verdict, a false alarm or a severity. |
| Sensitive data | Secrets, tokens, keys, emails, phones and card/ID numbers are masked on the whole text before chunking, in metadata and in model output. Masking is idempotent and consistent across the incident, so identities stay correlatable without being revealed. |
| Data leaving the environment | The model client re-masks the final request and blocks on any change; egress is off by default and non-loopback hosts need explicit configuration; the default model runs locally. No API key is stored in files, logs or manifests. |
| Unsupported conclusions | Verbatim-quote verifier, quote specificity rules, scoped root-cause evidence, deterministic causal classification/counterfactual/alternatives, computed confidence with hard caps (no verified root cause means low; probable/contributing capped below high), and a missing-evidence list built by code. |
| Tampered evidence/audit | Ledger provenance hash chain (`integrity.json` records verification, package hash, and run-manifest hash); approval records are bound to exact package bytes via `package_sha256`, sequenced, chained with `previous_hash`/`record_hash`, serialized with a file lock, and written to append-only `approval_log.jsonl`. Verification reports `verified`, `tampered`, `unverified_legacy`, or `missing`; tampered chains reject new writes. |
| Browser approval UI | Binds to loopback; rejects invalid `Host`, missing/cross-origin `Origin`/`Referer`, missing/wrong per-process CSRF tokens, and oversized forms; sends CSP, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, and `Cache-Control: no-store`; keeps package path resolution strictly under `RUNS`. |
| Rule 3 error-string hard-coding | Diagnostic ranking uses structural evidence semantics (`adapters/semantics.py`) rather than incident/error-string lookup tables; a regression test scans production code for forbidden error-phrase heuristics and scenario/expected leakage. |
| Unsafe remediation | Recommendations exist only for verified real incidents with a deterministic `CONFIRMED_CAUSE` and verified evidence IDs; status is always `PROPOSED_NOT_APPLIED`; the package approval gate is always `PENDING`; review records are separate and no apply endpoint or mutation command exists. |
| Access to expected answers | Scenario expected-answer files live only under `tests/expected`; benchmark ground truth is test-only and derived in `tests/benchmark/`, never written into bundles or imported by production code. The bundle guard refuses a root containing expected answers, and a leak detector fails the build if scenario names or expected quotes appear in production code or playbooks. |
| Runaway cost | Wall-clock, call and token budgets with explicit context-overflow detection; usage metered per purpose. |

## 9. Technical limitations and assumptions

- The verifier checks grounding (the quoted text exists in retrieved evidence and is relevant), not logical
  entailment. A grounded but wrong inference is possible.
- The default model is small (4B parameters, local). Triage is reliable on our scenarios; open-ended
  reasoning is deliberately limited to short, constrained calls. Development scenarios were partly used to
  tune generic rules; the held-out set is small (3 scenarios), so results do not establish general accuracy.
- Masking and injection detection are pattern-based and will miss unusual formats; the structural controls
  (envelope, no model-chosen tools, verifier) are the primary defence.
- One declared timezone applies to all un-zoned evidence. Evidence with no timestamp cannot be ordered.
  Binary and spreadsheet files are reported as unparsed.
- The synthetic large-log scenario exercises deferred-file literal search and paged reads on a
  multi-hundred-thousand-line log; throughput and benefit on production multi-gigabyte logs were not
  measured.
- Level 2 recommendation generation is deterministic and evidence-grounded. The package schema requires
  `PROPOSED_NOT_APPLIED` and the gate remains `PENDING`; approval decisions are stored separately in a
  hash-chained log and never apply changes. Human reviewers must validate production-specific impact
  before any implementation.
- Causal classification is a deterministic rubric over verified claims/evidence metadata, not a formal
  causal-inference engine; classifications outside `CONFIRMED_CAUSE` deliberately withhold remediation.
- Commit and agent embedding-search heuristics are structural and pattern-based; novel error formats
  may rank below stronger evidence and surface as probable/insufficient rather than confirmed.
- The independent benchmark (`tests/benchmark/`) generates 108 structurally diverse scenarios with
  ground truth derived from generator configuration. Structural checks run without a model; actual
  model-run counts and results are reported separately and honestly in
  `docs/FINAL_10_10_READINESS_REPORT.md`.
- Operational failure modes, resource caps, recovery steps, and security assumptions are documented in
  `docs/OPERATIONS.md`.

## 10. Reproducibility and attribution

Temperature 0, fixed seed, pinned model tag and digest, config hash, bundle-evidence digest, and
prompt-template hashes are written to every run's `run_manifest.json` and embedded in recorded replay
files. Recorded replay uses a versioned envelope with a response SHA-256 digest; replay fails closed on
corrupt/unsupported stores, digest mismatches, missing prompts, or manifest mismatches unless an explicit
override is requested. `verify_replay()` compares deterministic package payloads and reports exact
mismatch paths; legacy flat replay stores remain readable. `integrity.json` binds package bytes, ledger
chain head, and run-manifest hash. Usage (model calls, tool calls by phase, tokens, wall clock, memory,
external services) is declared in `docs/USAGE_DECLARATION.md`. Third-party libraries (pydantic, sqlglot,
networkx, Jinja2, PyYAML, tzdata) and their licences are listed in `THIRD_PARTY.md`; the code in this
repository was written by the team during the hackathon.
