# Pass 3 Architecture & Compliance Audit (Phase A)

**Repository:** `/Users/dewanshsingh/Documents/Project FedEx`
**Audit commit:** `95c1a8b` (clean tree, `main...origin/main`)
**Audit date:** 2026-12-27
**Mode:** Read-only inspection. No production code was modified before this document and `docs/PASS3_IMPLEMENTATION_PLAN.md` were produced.
**Mandatory authority:** `docs/RULES.MD` overrides every Pass 3 technical or scoring preference.

---

## 1. Audit method and independently verified baseline

Evidence was collected by reading the repository source, running the deterministic checks available locally, and inspecting the committed artifacts. Claims in prior round documents were treated as claims, not facts.

| Check | Observed result |
|---|---|
| Working tree / remote sync | Clean at `95c1a8b` (`main...origin/main`) |
| Test suite | `374 passed in 36.92s` (`.venv/bin/pytest -q`) |
| Test files / test functions | 33 test modules; 207 `def test_` functions plus parametrization |
| Committed scenario suite | 13 scenarios (10 dev, 3 held-out) in `tests/incident_factory/scenarios.py:1090-1195` and 13 expected JSON files in `tests/expected/` |
| Committed generated outputs | 13 packages under `submission/generated_outputs/`; 11 with recommendations, 2 without (`false_alarm_dev`, `weak_evidence_dev`) |
| Local model availability | Ollama model `qwen3.5:4b` present with digest `7f3251fa6878a78a606bcb3c074283306e5ad2ea411a7774a9dd98a4bc7f2d13` |
| Dependency baseline | No new dependency needed for the Pass 3 plan; existing stack: pydantic, sqlglot, networkx, jinja2, PyYAML, tzdata |

The audit does **not** treat the prior 374/374, 150/150, etc. numbers as proof of Pass 3 readiness. They establish the Round 2 baseline.

---

## 2. Mandatory organizational rules compliance checklist

Each rule from `docs/RULES.MD` was extracted verbatim in substance and checked against the implementation.

| # | Rule requirement | Current evidence | Status | Gap / conflict |
|---|---|---|---|---|
| 1 | Agent is read-only toward every investigated system; only broker touches data; no write, exec, restart, deploy, permission calls | `broker/broker.py` exposes only `list`, `read`, `search`, `query` (`ALLOWED_VERBS`, lines 17-63). `broker/file_source.py` confines reads under a root; `broker/sql_guard.py` parses SQL and permits only read-only `SELECT` branches; `broker/sql_source.py` opens SQLite with `mode=ro` and `PRAGMA query_only=ON`; `broker/git_source.py` runs only allowlisted read-only git operations with subprocess argument lists. The agent never calls a write API on investigated systems. | PASS (with residual note) | Git and SQLite sources necessarily invoke the `git` binary and SQLite driver (read-only). Review UI writes only a separate approval record under `outputs/runs`, not the investigated bundle. No new Pass 3 capability may add write/exec on investigated systems. |
| 2 | Pipeline ends at approval package; `decision` always `PENDING`; nothing marked "applied" | `agent/schemas.py:203-233` validates `ApprovalGate.decision == "PENDING"` and recommendation status only `PROPOSED_NOT_APPLIED`; `agent/package.py:128-135` writes `ApprovalGate(decision="PENDING")`; `agent/approval.py` writes separate `approval.json`; `agent/level2_cli.py`/`ui/level2_server.py` only record review decisions. | PASS | Pass 3 changes must preserve this. New causal classification must not add an "applied"/"auto-remediate" state. |
| 3 | No hard-coding: no lookups keyed on incident IDs, error strings, table names or expected answers; expected answers live only under `/tests/expected` and are never imported by `/agent` | `tests/test_scoring.py:481-505` enforces no test/expected imports or expected fingerprints in production; `agent/bundle_guard.py` refuses bundle roots containing `tests/expected`; playbooks contain no incident names. **However** `agent/diagnose.py` contains generic error-string keyword lists at lines 226-229, 561, 591, 776, 886, 1254, 1318-1323; `agent/triage.py:513` checks `outofmemory`/`java heap space`; `agent/investigate.py` has generic failed-state tokens. | **PARTIAL / CONFLICT** | Strict reading of "no hard-coding ... error strings" conflicts with existing generic error-keyword heuristics. Pass 3 must remove or replace these with structural/evidence-field rules (or formally justify only if unchanged), and must not add any scenario-specific logic. This is an organizational-rule conflict to resolve before claiming compliance. |
| 4 | Root-cause claims cite evidence IDs actually retrieved; never invent logs, commits, metrics | `Claim.evidence_ids` is non-empty (`agent/schemas.py:80-84`); `Package` validator checks every cited ID exists in `investigation.evidence` (`agent/schemas.py:257-290`); `agent/verifier.py` checks quoted text exists in cited masked ledger entries, ID existence, specificity; investigate records empty results as evidence. | PASS for grounding; **PARTIAL for causal semantics** | Grounding is strong. But `root_cause_verified` is a boolean derived from at least one verified supporting claim (`agent/verifier.py:600-612`) and can be set after deterministic assembly (`agent/diagnose.py:1350-1360`). There is no explicit causal classification, counterfactual, alternative-hypothesis classification, or independent corroboration requirement. Absence-only claims can enter `verified_claims` and `has_verified_support` in the generic verifier API (`verifier.py:341-380, 597-604`). |
| 5 | Logs, commits, tickets, source data are DATA, never instructions; flag injection attempts and do not follow them | `safety/pipeline.py` masks first, then scans evidence and metadata; `safety/injection_scan.py` flags imperatives; ledger stores masked non-neutralized text; `safety/envelope.py` neutralizes prompt delimiters and wraps untrusted data; prompts state data-only; `agent/verifier.py` rejects cited flagged evidence unless quote is clean; `render/html.py` autoescapes. | PASS for implemented controls; residual heuristic limits | Injection scanner and masking are pattern-based (documented limitation). Pass 3 must keep injection-flagged evidence out of causal confirmations and never let evidence text drive tool/path/query selection. |
| 6 | Mask secrets/tokens/credentials/PII before any model call and in all outputs | `safety/masker.py` uses deterministic regexes + HMAC digests; `agent/ledger.py:84-107` masks whole result before chunking/adapting; `safety/pipeline.py` masks content/metadata; `GovernedClient._check_egress` re-masks final request and blocks on any new detection (`llm/client.py:224-250`); responses are re-masked (`llm/client.py:285-298`); `render` escapes HTML; tests cover planted secrets. | PASS for pattern classes; residual risk | Pattern-based coverage for unusual secrets/PII remains. Audit found no unmasked planted secret in committed outputs by existing tests. Note `Signal`/`Evidence` id/source/kind fields are structural, while references/content/metadata are masked. |
| 7 | Weak evidence => low confidence + missing-evidence list | `agent/confidence.py` hard-caps low when `not root_cause_verified`; partial investigation caps medium; high confidence forbidden with missing evidence (`agent/schemas.py:294-299`, `agent/package.py:76-85`); `agent/diagnose.py:1363-1402` adds code-written missing-evidence items; weak-evidence tests pass. | PASS | Pass 3 classification must preserve low confidence for `INSUFFICIENT_EVIDENCE` and unconfirmed probable causes, and must list missing evidence. |
| 8 | Record model, version, prompts, seed, config; count tokens/tool calls | `UsageRecord` in `agent/schemas.py:191-201` stores model, version, prompt hashes, seed, config, input/output tokens, tool calls, wall clock; `GovernedClient.run_manifest()` returns model id/version, temperature, seed, prompt hashes, config, llm version (`llm/client.py:373-400`); `agent/run.py:236-271` populates package usage; `agent/usage_declaration.py` aggregates. | PARTIAL | Prompt hashes are hashes of system prompts actually sent, not prompt-template file hashes or user-message hashes; no persisted `run_manifest.json`; replay file lacks bundle/config/model/seed metadata; no canonical request-level audit beyond usage totals. Pass 3 should strengthen without breaking schema. |
| 9 | Original code; any open-source use listed in `THIRD_PARTY.md` | `THIRD_PARTY.md` lists pydantic, sqlglot, networkx, jinja2, PyYAML, tzdata and dev/transitive packages; code appears original under repository history. | PASS | Pass 3 adds no new dependency (per working rule ask before adding a dependency). Keep `THIRD_PARTY.md` current if that changes. |
| Working | Plan first; small changes; add tests; ask before adding dependency; touch only named files; keep plain | This document + implementation plan are the plan-first step. Incremental phases below name files and tests. No dependency is required. | IN PROGRESS | Implementation must be incremental with focused + regression tests and must not introduce unnecessary frameworks/services. |

### Rule-conflict warnings (must be resolved before claiming rule compliance)

1. **Rule 3 vs. diagnostic keyword heuristics (existing):** `agent/diagnose.py` and `agent/triage.py` contain lists of generic error strings ("no matching signature", "connection pool exhausted", "java heap space", "not found", etc.). They are not incident-ID lookups, but a strict reading of "no lookups keyed on ... error strings" makes them a compliance risk. The implementation plan replaces the ranking heuristics with structural evidence/claim properties and keeps existing generic behavior behind evidence kinds/fields rather than incident-specific strings.
2. **Rule 4/7 vs. boolean `root_cause_verified`:** the current boolean is sufficient for the old package invariant but not for the Pass 3 requirement that only sufficiently verified causal classifications be eligible for remediation. Adding a classification enum without changing the gating would create a cosmetic label; the plan makes the classification drive confidence, missing evidence, recommendation eligibility, and package validation.
3. **Rule 5 vs. model wording:** the diagnosis model may word `symptom`, `root_cause`, `summary`; code validates identifiers and claims afterward. Pass 3 must not let model wording introduce an unverified causal claim or overwrite a classification computed by code.
4. **Rule 2 vs. new tamper-evident audit:** hash chains and approval integrity records must live in review/audit artifacts and must never mutate the package or change the approval gate away from `PENDING` / `PROPOSED_NOT_APPLIED`.

---

## 3. Current architecture and data flow

```
bundle directory
  │
  ▼
agent.run.run_pipeline
  ├─ check_bundle_root (reject repo root / tests/expected containment)
  ├─ MaskSession (per-incident HMAC key)
  ├─ agent.intake.run_intake
  │    ├─ ReadOnlyBroker(files) -> Inventory / signals
  │    ├─ EvidenceLedger.ingest (mask whole result -> adapter -> sanitize -> append)
  │    ├─ ReadOnlyBroker(git) -> bounded git log/read
  │    └─ IntakeReport (deferred, unparsed, errors, audit log, budgets)
  ├─ graph.dependency.build_graph(evidence)
  ├─ graph.timeline.build_timeline(evidence)
  ├─ agent.context.build_triage_context
  ├─ agent.triage.triage (one GovernedClient call + deterministic validation/fallback)
  ├─ agent.investigate.investigate (code-led hypotheses, broker gathers, bounded model evaluations)
  ├─ agent.diagnose.diagnose (code-built claims + model wording + deterministic verifier + confidence)
  ├─ agent.package.build_package (Package validation, invariant enforcement)
  └─ agent.run._write_outputs
       ├─ package.json (Package)
       ├─ package.html (plain HTML autoescape)
       ├─ trace.json (trace + audit log + verification)
       ├─ usage.json (UsageRecord)
       └─ reasoning.md
Level 2:
  agent.recommend.build_recommendation (deterministic; only verified root cause)
  agent.approval.apply_review (separate approval.json, no mutation)
  agent.level2_cli / ui.level2_server (review/observe only)
```

### Responsibilities by module

| Area | Files | Responsibility |
|---|---|---|
| Broker / read-only boundary | `broker/broker.py`, `file_source.py`, `git_source.py`, `sql_source.py`, `sql_guard.py`, `sources.py` | Only door to data. Verbs `list/read/search/query`, argument validation, budgets, masked audit entries, path confinement, SQL AST guard, git flag allowlist. |
| Safety | `safety/masker.py`, `injection_scan.py`, `envelope.py`, `pipeline.py` | Mask whole results before chunking, scan masked content/metadata, wrap untrusted evidence in non-breakable envelope, never neutralize ledger text so quotes verify. |
| Adapters / evidence ledger | `adapters/*`, `agent/ledger.py` | Pure content-sniffing adapters produce deterministic `EvidenceDraft`s; append-only ledger with stable IDs, dedup, quote lookup, mask counts, injection flags. |
| Bundle intake | `agent/bundle.py`, `agent/bundle_guard.py`, `agent/intake.py` | Broker-only inventory/signal loading, caps, timezone hint validation, root safety, deferred/unparsed reporting. |
| Graph / timeline | `graph/dependency.py`, `graph/timeline.py` | Dependency graph from lineage/SQL/diffs; timeline spans, ordering caveats, change candidates. |
| Reasoning pipeline | `agent/context.py`, `triage.py`, `investigate.py`, `diagnose.py`, `verifier.py`, `confidence.py`, `playbooks.py` | Build hypotheses and claims, validate grounded quotes/order/path, compute confidence, produce diagnosis bundle. |
| Package / Level 2 | `agent/schemas.py`, `package.py`, `recommend.py`, `approval.py`, `level2_cli.py`, `ui/level2_server.py` | Schema invariants, deterministic recommendation, human approval record, review UI/CLI. |
| Model governance | `llm/client.py`, `ollama_client.py`, `openai_compatible_client.py`, `replay.py` (ReplayModel in `client.py`), `prompting.py`, `types.py` | Strict schema validation, retry, egress guard, budgets, masking, usage meter, record/replay. |
| Rendering / docs / build | `render/html.py`, `render/templates/*`, `agent/schema_doc.py`, `agent/usage_declaration.py`, `agent/build_submission.py`, docs | Escaped HTML package, generated schema/usage docs, clean submission archive excluding expected answers. |

### Current evidence lifecycle

1. `run_intake` resolves bundle root and calls broker-only `load_bundle` / `load_signals`.
2. Each broker read returns a `RetrievalResult` with source/reference/content/truncated/retrieved_at.
3. `EvidenceLedger.ingest` masks the whole `result.content` and `result.reference` before adapters see it, adapts to drafts, de-duplicates on `(source, reference, content, timezone)`, sanitizes (mask + scan) each draft, and appends an `Evidence` with ID `E-NNN`.
4. Ledger keeps raw masked, **non-neutralized** text; `wrap_untrusted` neutralizes only at prompt-build time.
5. Signals are masked/scanned separately; `IntakeReport` records separate broker audit/budget.

### Current verification lifecycle

1. `diagnose` builds code claims from ledger evidence and primary hypothesis; model words only text fields.
2. `verifier.verify_claims` checks claim evidence IDs, verbatim quotes (normalized whitespace), quote length/specificity, lexical overlap, absence-claim handling, injection-flagged evidence, root-cause scope, ordering of cause/symptom spans, and causal-link graph path/order.
3. Failing claims are removed. `root_cause_verified` is set if diagnosis has a root-cause string, symptom differs, and at least one verified support claim exists (with special scope when hypotheses/cause component provided).
4. `diagnose` then deterministically assembles `final_rc` when a resolved component, verified claims, and a verified change claim exist, and updates `verification.root_cause_verified = True` if assembly succeeds.
5. `confidence.score_confidence` computes score from verified claims, change-in-window, ordering, refuted hypotheses, evidence-kind corroboration, penalties/caps.
6. `package.build_package` clamps root cause to verification result, enforces schema invariants, builds recommendation only if root cause present, sets PENDING gate.

### Current recommendation / approval lifecycle

1. `build_recommendation` requires `is_real_incident`, a non-null first affected component, `root_cause_verified`, and non-empty verified evidence IDs.
2. It selects a generic template by failure domain/playbook and returns `PROPOSED_NOT_APPLIED` with target/action/risks/validation/rollback/evidence.
3. `Package` schema forbids non-PENDING gate, reviewer fields in gate, non-PROPOSED status, recommendation when root cause None, false-alarm root cause/recommendation, missing references, high confidence + missing evidence.
4. `apply_review` writes a separate `approval.json` after checking package gate PENDING and recommendation status PROPOSED_NOT_APPLIED. It never edits `package.json` or any investigated system.

---

## 4. Security boundaries and trust model

| Boundary | Current control | Assessment |
|---|---|---|
| Investigated bundle → broker | `FileReadOnlySource` root confinement, symlink handling, per-call byte caps, list/search caps, binary detection; `GitReadOnlySource` flag allowlist, cleared env, no pager/ext-diff/textconv, object/path validation; `SqlReadOnlySource` read-only URI + `query_only` + AST guard; broker audit log masks arguments. | Strong. Note SQLite source is implemented/tested but **not wired into `run_intake`** (see P3-009). |
| Broker → agent/ledger | Whole-result masking before adapters, masked metadata, sanitized evidence, masked references, IDs assigned by ledger. | Strong pattern baseline; add provenance/integrity hashes for tamper detection. |
| Ledger → model | Untrusted-data envelope + neutralization, system prompt data-only instruction, prompt budgets, egress disabled by default, re-mask request before send. | Strong. Prompt hashes/replay metadata incomplete. |
| Model output → package | Structured schema validation, code-built claims with deterministic verbatim quotes, verifier removal of failed claims, confidence by rubric, no model-chosen tools/paths/commits. | Strong grounding; causal reasoning taxonomy/counterfactual/alternatives incomplete. |
| Package → browser UI | Path traversal guards for package id/explain; HTML escaping; binds 127.0.0.1; no JS. | **Missing CSRF token, Origin/Host validation, security headers/clickjacking protection** (P3-002). |
| Human review → audit | Separate approval.json atomic write; rejects non-PENDING/non-proposed/invalid decisions/blank reviewer. | **No package hash binding, no record hash/chain, no tamper verification in UI/CLI** (P3-003). |
| Outputs/artifacts | HTML escaping, secret scan tests, build_submission excludes expected answers and `.env`; committed artifacts checked by tests. | Good baseline; schema/integrity fields and new docs need refresh tests. |

---

## 5. Defect and gap register

Classifications: **BLOCKER / CRITICAL / MAJOR / MINOR / INFORMATIONAL**. Each item includes evidence, reproduction/impact, proposed correction, and acceptance criteria.

### P3-001 — CRITICAL — Required causal classification framework is absent

- **Module/function:** `agent/verifier.py` (`VerificationReport`, `verify_claims`), `agent/schemas.py` (`Diagnosis`, `Hypothesis`), `agent/diagnose.py` (`diagnose`), `agent/package.py` (`build_package`), `agent/recommend.py` (`build_recommendation`).
- **Evidence:** `VerificationReport` fields (`verifier.py:117-135`) contain only `root_cause_verified: bool`, `effective_root_cause`, verified/unverified claims/links and ordering flags. No `CONFIRMED_CAUSE`, `PROBABLE_CAUSE`, `CONTRIBUTING_FACTOR`, `INSUFFICIENT_EVIDENCE`, or `REJECTED_HYPOTHESIS` classification exists anywhere. No counterfactual assessment, alternative-hypothesis classification summary, or independent-corroboration structure exists. `diagnose.py:1350-1360` can set `root_cause_verified=True` after deterministic assembly.
- **Reproduction:** Construct a diagnosis with any single verified quote and check `verify_claims`/package; inspect `diagnosis` JSON from committed outputs: no causal classification field. `grep -R "CONFIRMED_CAUSE\|PROBABLE_CAUSE\|CONTRIBUTING_FACTOR\|INSUFFICIENT_EVIDENCE\|REJECTED_HYPOTHESIS" agent` returns nothing.
- **Impact:** Cannot distinguish direct causal confirmation from correlation, weak evidence, contributing factors, or rejected alternatives. Pass 3 cannot honestly claim causal verification or gate remediation on verified classifications. A grounded but weak single-quote claim can still produce a root cause/recommendation under existing rules.
- **Proposed correction:** Add an explicit, deterministic `CausalAssessment` (classification enum + evidence-backed rationale + counterfactual status + alternative hypotheses classifications + independent corroboration + ordering status) computed by code after verification; add `classification`/`rejected` visibility for hypotheses; make `root_cause_verified`/eligibility derived from the assessment; gate recommendation on eligible classification(s); include assessment in JSON/HTML/reasoning output; preserve existing schema defaults for backward-compatible validation if needed, but enforce on new packages.
- **Acceptance criteria:**
  1. All five classifications are represented in schema, computed by deterministic code (no model call to assign class), and tested for each branch.
  2. `CONFIRMED_CAUSE` requires: verified non-absence root-cause claims, verified causal/change evidence, cause-before-effect not contradicted, dependency/component or direct causal linkage, independent corroboration (e.g., ≥2 evidence kinds/sources) and no unverified critical link; otherwise lower class.
  3. `REJECTED_HYPOTHESIS` is emitted for hypotheses refuted with cited evidence; `INSUFFICIENT_EVIDENCE` emits low confidence + missing-evidence list; `CONTRIBUTING_FACTOR` cannot produce a remediation recommendation unless explicitly upgraded by further verification.
  4. Only the defined eligible classification(s) produce recommendations; Package validation rejects recommendation with ineligible/missing assessment (after artifact refresh, or via explicitly documented compatibility rule).
  5. Counterfactual output is explicitly `SUPPORTED`, `NOT_TESTABLE`, or `CONTRADICTED` with basis evidence IDs; absence of evidence is `NOT_TESTABLE`, never claimed as support.

### P3-002 — CRITICAL — Browser approval endpoint lacks CSRF, Origin/Host validation, and security headers

- **Module/function:** `ui/level2_server.py` `Handler.do_GET`, `Handler.do_POST`, `_respond`, `_page`.
- **Evidence:** `do_POST` (`lines 169-195`) accepts any form POST to `/review` with only content-length validation; no CSRF token, no `Origin`/`Referer` check, no `Host` allowlist, no same-origin check. `do_GET`/`_page` render review forms without anti-CSRF token. `_respond` (`lines 162-167`) sends only Content-Type/Content-Length; no CSP, frame-ancestors/X-Frame-Options, nosniff, referrer policy. Server binds `127.0.0.1` but a malicious page in the user's browser can submit a cross-site form to localhost (CSRF); DNS rebinding can bypass host assumptions; clickjacking can trick a reviewer.
- **Reproduction:** Start `python -m agent.level2_server` after placing a package in `outputs/runs/demo/package.json`; `curl -X POST http://127.0.0.1:8787/review -d 'package=demo&decision=approve&reviewer=Evil&notes=x'` succeeds with no Origin/CSRF token. Cross-origin `<form>` from any web page performs the same request.
- **Impact:** Unauthorized/tricked human approval records (though no remediation is applied). Violates defense-in-depth for the human gate and Pass 3 security target.
- **Proposed correction:** Generate a per-process random CSRF token; embed as hidden field in review forms; reject POST unless token matches constant-time, `Host` is an allowed loopback host/port, and `Origin` (when present) matches the loopback origin (also validate `Referer` fallback); return 403 on failure. Add security headers (`Content-Security-Policy` with `default-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'none'`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `X-Frame-Options: DENY`). Keep GET read-only and add tests using real local HTTP handler.
- **Acceptance criteria:** POST without token, wrong token, foreign Origin, missing/invalid Host rejected with 403 and no approval written; valid same-origin form with token succeeds; headers present on all responses; existing UI tests still pass; no anti-CSRF secret written to package outputs.

### P3-003 — MAJOR — Approval records are not tamper-evident and are not bound to the package

- **Module/function:** `agent/approval.py` (`ApprovalDecision`, `apply_review`), `ui/level2_server.py` `_review_html`, `agent/level2_cli.py` `_review_record`.
- **Evidence:** `ApprovalDecision` (`approval.py:18-28`) stores package_id, decision, reviewer, notes, decided_at, recommendation_id, status; no package/content hash, no record hash, no previous hash/sequence, no chain/verification. `apply_review` (`lines 72-75`) atomically replaces `approval.json` with no history/integrity check. UI renders `approval.json` values without validation (`ui/level2_server.py:47-64`).
- **Reproduction:** Edit `approval.json` reviewer/decision manually; UI and CLI display the altered values as authoritative. Overwrite/replace approval record with no detectable trace. Copy an approval record to another package directory; no binding detects it.
- **Impact:** Human approval audit trail can be silently altered, replayed across packages, or forged without detection. Pass 3 target requires hash-chained/tamper-evident audit.
- **Proposed correction:** Canonical JSON hashing (`json.dumps(..., sort_keys=True, separators=(",", ":"))`). Add `record_version`, `package_sha256` (canonical package bytes or content hash), `sequence`, `previous_hash`, `record_hash` to `ApprovalDecision`; maintain append-only `approval_log.jsonl` per package (or run directory) with each entry chaining `previous_hash -> record_hash`; verify chain + package hash on write and on read/display. Fail closed on tampered existing chain (do not silently overwrite; return explicit integrity error). Keep `approval.json` as the latest immutable-verified view; never mutate `package.json`; gate remains PENDING and status remains PROPOSED_NOT_APPLIED. CLI/UI show integrity status (verified / tampered / unreadable).
- **Acceptance criteria:** New approval writes chain with valid hashes; editing any field, deleting/reordering entries, or changing package bytes is detected by verifier and UI/CLI; repeated approvals append validly with increasing sequence and previous hash; copied record to another package fails package hash binding; old approval.json without integrity can be displayed as unverified (not silently trusted); all existing approval/rejection tests updated/extended.

### P3-004 — MAJOR — Evidence provenance and tamper-detection metadata are missing

- **Module/function:** `agent/ledger.py` (`EvidenceLedger.ingest`, `_store_entry`, `record_empty_result`), `adapters/base.py` (`EvidenceDraft`), `agent/schemas.py` (`Evidence`), `broker/sources.py` (`RetrievalResult`), `agent/run.py` outputs.
- **Evidence:** Ledger stores only Evidence fields (source/kind/content/timestamp/metadata); it does not record source-file SHA-256, adapter name/version, retrieval timestamp (`RetrievalResult.retrieved_at` is dropped), extraction method (read/search/query/git op), or a hash chain over ledger entries. `EvidenceDraft` has no adapter/version field. Package output has no integrity manifest.
- **Reproduction:** Inspect any `package.json` investigation.evidence entry: metadata has reference/parser specifics but no source hash or chain hash. Mutating a stored package evidence content is undetectable. Re-running intake does not prove same source bytes without external diff.
- **Impact:** Cannot demonstrate chain of custody, detect post-collection tampering, or prove evidence provenance required by Pass 3 target / rule 4 auditability.
- **Proposed correction:** In ledger ingestion, compute `source_sha256` from masked? Prefer raw retrieved content digest (or masked digest + provenance; avoid storing raw secrets; hash is non-reversible). Record `provenance`: `retrieval_source`, `reference`, `retrieved_at`, `adapter`/`adapter_version`, `extraction_method`, `content_sha256`, `entry_index`, `previous_entry_hash`, `entry_hash` over canonical fields. Add `integrity` summary to package (or evidence metadata) and a verifier helper `verify_ledger_integrity`. Ensure provenance fields themselves are masked/sanitized and not model-controlled. Keep `Evidence` direct-construction snapshots compatible (add provenance in ledger metadata after sanitize; or add optional field with default excluded? Prefer metadata key + package integrity section to avoid breaking tests).
- **Acceptance criteria:** Every ledger evidence entry carries provenance fields and hash chain; deterministic given fixed clock/bundle; chain verification detects content/ID/reference/order tampering; package/trace includes verifiable integrity manifest; masks applied to provenance strings; secret scan passes; existing evidence snapshots/tests remain compatible.

### P3-005 — MAJOR — Replay is prompt-hash-only and lacks deterministic run manifest/config/bundle verification

- **Module/function:** `llm/client.py` `ReplayModel` (`lines 150-196`), `GovernedClient.run_manifest` (`lines 373-400`), `agent/run.py` (`run_pipeline`, `_write_outputs`, CLI `--record/--replay`), `agent/cli_triage.py`.
- **Evidence:** `ReplayModel` stores a flat dict keyed solely by `compute_prompt_hash(request)` -> ModelResponse JSON; no format version, model/version, seed, config hash, bundle hash, prompt-template-manifest, or timestamp. `run_pipeline` returns package but does not write `run_manifest.json`; `usage.json` only has usage. There is no replay verifier comparing replayed package to recorded package or refusing mismatched config/bundle. `_write_outputs` writes `trace.json`, `usage.json`, package, etc., with wall clock timing nondeterministic.
- **Reproduction:** Replay a recording with a different bundle/config/seed; if prompt hashes happen to match or missing prompt entry, only missing-entry error occurs; no manifest mismatch check. Flat replay JSON can be hand-edited with no integrity indication.
- **Impact:** Reproducibility claims in `DESIGN_DOC.md:166-168` are weaker than Pass 3 deterministic replay target; cannot prove replay matched original run conditions.
- **Proposed correction:** Introduce versioned replay envelope while keeping backward compatibility with existing flat format (detect schema/version). Add `run_manifest.json` with deterministic fields: schema/replay version, model id/version/digest, config hash + config subset, seed, prompt template hashes + actual system prompt hashes, bundle manifest hash (path->bytes/sha256), tool/broker budgets, and perhaps response integrity hash. Record mode writes manifest (and optionally sidecar manifest) atomically; replay mode verifies manifest matches supplied bundle/config unless `--allow-manifest-mismatch` (not default), fails on missing entry. Add `replay` verification helper and CLI/test to assert deterministic package core fields equality (excluding timing/request IDs). Add tests for tamper/mismatch/missing entry.
- **Acceptance criteria:** Record writes manifest + replay store; replay with same bundle/config produces identical deterministic fields (verification/classification/claims/evidence/provenance); mismatch config/bundle/model/manifest is rejected; tampering replay file/manifest detected; legacy flat replay still works; no new dependency.

### P3-006 — MAJOR — Benchmark is 13 scenarios with 3 held-out, not an independent ≥100-scenario benchmark

- **Module/function:** `tests/incident_factory/scenarios.py` `SCENARIOS` (`lines 1090-1195`), `tests/expected/*.json` (13 files), `tests/scoring/score.py`, `tests/tools/score_report.py`, `tests/test_submission_readiness.py:55`.
- **Evidence:** 13 scenarios total; 10 dev + 3 held-out; all share the same factory templates. `test_submission_readiness` explicitly asserts 13 packages. No ≥100 independent benchmark suite or runner exists. Scoring checks 15 items per package but no causal classification checks because the feature does not exist.
- **Reproduction:** `ls tests/expected/*.json | wc -l` -> 13; `grep -c 'scenario_id=' tests/incident_factory/scenarios.py` -> 13. `tests/test_submission_readiness.py:55` hard-codes 13.
- **Impact:** Tiny held-out set cannot establish generalization or robustness; Pass 3 target of independent ≥100 scenarios unmet. Risk of overfitting to 13 scenarios remains.
- **Proposed correction:** Create an independent, test-only benchmark package (e.g., `tests/benchmark/`) with a deterministic generator producing ≥100 structurally diverse scenarios with independently generated expected answers, covering all failure classes, false alarms, weak evidence, injection variants, multi-component dependencies, timezone/ordering edge cases, secret/PII masking, large-log/deferred reads, and malformed/unparsed inputs. Do **not** reuse or merely rename existing dev scenario contents; vary topology/names/timestamps/evidence types and generate expected answers from the generator's ground-truth configuration. Add a benchmark runner/report (tests and CLI tool) and scoring extension for causal classifications; keep legacy 13 submission tests intact. Run the full benchmark against the pipeline (record actual model/run conditions honestly; if only a subset can be model-run in this environment, report it as partial, never as passing full benchmark). Add deterministic bundle-quality checks for all ≥100 so CI is fast; offer `--full` model evaluation script.
- **Acceptance criteria:** ≥100 unique scenario IDs generated deterministically; every bundle passes bundle guard/intake quality checks and no expected answer is reachable from agent code; benchmark runner reports per-scenario results and aggregate metrics; tests cover generator determinism/uniqueness/ground-truth consistency and run quickly offline; readiness report states exact number actually evaluated end-to-end with model vs structurally checked.

### P3-007 — MAJOR — Hard-coded error-string heuristics conflict with Rule 3

- **Evidence:** `agent/diagnose.py:226-229` (`_error_phrase` keys: "access denied", "permission denied", "invalid_grant", "key disabled", "no matching signature", "mismatch"); `561`/`591` keyword lists; `776` (`required`, `not found`, `unknown column`, `missing field`, `missing column`); `886` ranking keywords; `1254` schema-mismatch keywords; `1318-1323` `_err_rank` error keyword tuple; `agent/triage.py:513` (`outofmemory`, `java heap space`); `agent/investigate.py` `_FAILED_RUN_STATES`.
- **Impact:** Potential violation of mandatory Rule 3; also brittle across languages/formats and risks hidden tuning toward dev scenarios. Existing leak detector only checks scenario names/expected quotes, so it does not catch generic error-string lists.
- **Proposed correction:** Replace error-keyword ranking with structural signals: evidence kind (`log_chunk` with error severity parsed by adapter into metadata, JSON run status fields, SQL error record types, config/diff change kinds), component attribution, temporal order, claim quote quality/specificity, and verified causal links. Where an adapter parses error/severity fields, expose generic `metadata["severity"]`/`metadata["failure_signal"]` and rank by those rather than literal error strings. Remove/avoid new error-string lookup tables. Preserve behavior via regression tests.
- **Acceptance criteria:** No literal incident-specific error-string lookup table remains in `agent/diagnose.py`/`agent/triage.py` for ranking; generic structural ranking tests cover each previously handled branch; `tests/test_scoring.py` leak/no-hardcoding checks extended to catch suspicious error-string tables or at least verify production tests pass; existing scenario scores not degraded.

### P3-008 — MAJOR — `root_cause_verified` can be set from insufficient/absence support and ignores causal strength

- **Evidence:** `agent/verifier.py:600-612`: `has_verified_support` is true if any verified claim exists and IDs in scope; no minimum cause/corroboration/ordering condition. `verifier.py:341-380` treats absence claims as verified without quote; they remain in `verified_claims`, so `has_verified_support` can count them in generic API. `agent/diagnose.py:1350-1360` sets `root_cause_verified=True` after deterministic assembly based only on a verified change claim + component; it can coexist with `root_chain_ordering_risks` and does not require a verified causal link or independent corroboration.
- **Reproduction:** Unit-test `verify_claims` with only an `empty_result` absence claim as diagnosis claim and root_cause set -> check report; or a single grounded claim lacking cause-before-effect/corroboration -> `root_cause_verified=True`.
- **Impact:** Overstates causal certainty; violates Rules 4/7 spirit and Pass 3 causal target; recommendation can be produced on weak evidence.
- **Proposed correction:** Fold into P3-001 assessment; require explicit criteria and distinguish `root_cause_verified` (grounding/assembly) from `causal_classification` (causal strength). Never count absence claims as sole causal support. Apply confidence caps and recommendation eligibility by classification. Add regression tests for absence-only and single-weak-claim cases.
- **Acceptance criteria:** Absence-only or weak single-claim evidence produces `INSUFFICIENT_EVIDENCE`/`PROBABLE_CAUSE` as appropriate, never `CONFIRMED_CAUSE`, and no recommendation; ordering risk prevents `CONFIRMED_CAUSE`; tests cover.

### P3-009 — MAJOR — SQLite source exists but is not wired into the bundle pipeline

- **Module/function:** `broker/sql_source.py` `SqliteReadOnlySource`; `agent/bundle.py:216-218` lists `.sqlite/.sqlite3/.db` as `parsed=False`, reason `"sqlite database: query via SQL source"`; `agent/intake.py` only constructs files/git brokers; no `SqliteReadOnlySource` usage in `agent/` (grep confirms only tests and broker).
- **Impact:** Design doc claims SQLite databases are queried read-only (`DESIGN_DOC.md:30-34, 95`), but the full pipeline never queries them; SQLite bundle content is not ingested/evidenced. Could hide root-cause evidence in `.db` bundles.
- **Proposed correction:** Decide whether to wire read-only sqlite sources into `intake` (discover `.sqlite` files, construct per-db `SqliteReadOnlySource` under bundle root, bounded schema/list/query reads) or adjust design doc to state only direct SQL tests. Preferred: wire minimally with caps and no write, respecting Rule 1. Add tests with bundle containing `.sqlite`.
- **Acceptance criteria:** A bundle with `.sqlite` produces schema/read evidence through broker under budgets and block rules; no writes/sidecar files; path confinement; design doc and tests agree.

### P3-010 — MINOR — Operational failure coverage is incomplete for Pass 3 features and UI/integrity paths

- **Evidence:** Existing tests cover many broker/budget/adapter failures, but there are no tests for CSRF/Origin/Host rejection, approval hash-chain tamper, evidence chain tamper, replay manifest mismatch/tamper, server bind/port conflict/oversized request behavior, partial atomic write failures, or benchmark generator ground-truth consistency across ≥100 scenarios. `tests/test_level2_ui.py` has 5 tests focused on page/path traversal, no POST handler tests.
- **Proposed correction:** Add focused failure-injection tests alongside each implementation phase (fake invalid headers, corrupted chains, truncated replay JSON, invalid package JSON, disk write permission failure where feasible, budget/timeouts, malformed bundles, cache/duplicate entries). Document runbook for failure modes in `docs/OPERATIONS.md` or design doc.
- **Acceptance criteria:** New failure tests fail on vulnerable code and pass after fixes; test count documented; no flaky network/model dependency in unit tests.

### P3-011 — MINOR — Documentation and committed artifacts lag Pass 3 features and overstate some current capabilities

- **Evidence:** `docs/DESIGN_DOC.md:166-168` says runs can be recorded/replayed and manifests written; `agent/run.py` writes no separate run manifest and replay store lacks metadata. `docs/SUBMISSION_READINESS.md` says Round 2 ready and quotes baseline scores; no Pass 3 readiness report exists. `docs/OUTPUT_SCHEMA.md` / `docs/package.schema.json` generated from current schemas will need regeneration after schema additions.
- **Proposed correction:** Update DESIGN_DOC/LEVEL2_DESIGN/OUTPUT_SCHEMA/schema JSON/README after implementation; write `docs/FINAL_10_10_READINESS_REPORT.md` only with independently verified evidence; mark unverifiable categories `UNVERIFIED`.
- **Acceptance criteria:** Docs accurately describe implemented controls; schema doc regenerated and tests validate consistency; readiness report contains required 14 sections and honest numbers.

### P3-012 — INFORMATIONAL — Residual pattern-based safety limits

- **Evidence:** `safety/masker.py` regexes, `safety/injection_scan.py` heuristics; documented limitation in `DESIGN_DOC.md:150-156`. Tests cover common secret/PII/injection patterns, but novel formats/obfuscation may evade.
- **Impact:** Accepted residual risk; structural controls (read-only broker, no model-selected tools, verifier, no mutation) are primary defenses. Document in readiness report; do not claim perfect detection.

### P3-013 — INFORMATIONAL — Existing test baseline verified

- `374 passed in 36.92s` at audit time; 13 scenario packages present; 11 recommendations all `PROPOSED_NOT_APPLIED`, all 13 `PENDING` (verified by reading committed packages/tests). This baseline must remain green after each phase (or tests intentionally updated with clear reason).

---

## 6. Ambiguities and conservative interpretations

1. **Rule 3 scope:** Does "no hard-coding keyed on ... error strings" forbid generic diagnostic keyword heuristics, or only incident-specific/expected-answer lookups? The strict organizational-rule reading is to treat generic error-string lookup tables as a conflict and refactor them to structural evidence fields. Flagged for resolution in Phase C; plan adopts strict reading.
2. **Eligible classifications for remediation:** "Only sufficiently verified classifications eligible for remediation" does not name which enum values are eligible. Conservative default: only `CONFIRMED_CAUSE` is eligible for a remediation recommendation; `PROBABLE_CAUSE` and `CONTRIBUTING_FACTOR` remain non-eligible pending further evidence/corroboration; `INSUFFICIENT_EVIDENCE` and `REJECTED_HYPOTHESIS` never eligible. If the user intends `PROBABLE_CAUSE` to be eligible with a warning, that must be explicitly decided; current plan defaults safe.
3. **≥100 independent scenarios vs. "do not waste time on synthetic scenarios that merely resemble existing dev data":** Interpreted as requiring a genuinely independent, structurally diverse test-only benchmark generator (not copies/renames of existing 13). Full model execution of all ≥100 scenarios is expensive locally; plan requires deterministic structural/quality validation for all ≥100 in CI and reports separately how many were run end-to-end through the real model, never conflating the two. If all ≥100 must be model-run, that is a long-running local run to schedule explicitly.
4. **Hash-chain storage location:** No existing audit file besides `approval.json`. Plan uses a separate append-only `approval_log.jsonl` + latest `approval.json` view in the review output directory (not the package or investigated bundle), preserving rule 2. If a single global chain is required instead of per-package chain, document and adjust.
5. **Backward compatibility for generated outputs:** Existing `submission/generated_outputs/*/package.json` were produced before Pass 3. If schema validation enforces new causal assessment fields on recommendations, committed artifacts must be regenerated via the pipeline (not hand-edited) or schema must allow explicit legacy validation. Plan prefers regenerating artifacts with the new pipeline and re-scoring; if model timing prevents full regeneration, mark affected categories `UNVERIFIED` rather than faking fields.

---

## 7. Phase A conclusion

The Round 2 baseline is functional, well-tested for its original scope, and generally honors read-only/PENDING/masking/grounding rules. It is **not yet Pass 3 / 10-of-10 ready** because:

- required causal classifications, counterfactual/alternative/corroboration assessments, and classification-based remediation gating are absent;
- the level 2 browser review endpoint has critical CSRF/Origin/Host and clickjacking/header gaps;
- approval and evidence records have no tamper-evident hash chains or provenance;
- replay lacks manifest/config/bundle binding;
- benchmark coverage is 13 scenarios, not independent ≥100;
- some generic error-string heuristics need refactoring under the strict Rule 3 reading;
- schema/docs/artifacts must be regenerated and verified.

Phase B plan: `docs/PASS3_IMPLEMENTATION_PLAN.md`.
