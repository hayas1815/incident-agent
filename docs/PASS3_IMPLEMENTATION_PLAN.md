# Pass 3 Implementation Plan (Phase B)

**Authority:** `docs/RULES.MD`; any conflict between a technical target and the rules is resolved in favor of the rules.
**No new dependency is required** (working rule: ask before adding a dependency).
**No production code changes are made until this plan and `docs/PASS3_ARCHITECTURE_AUDIT.md` are in place.**

## Priorities

| Priority | Defect | Why first | Dependency |
|---|---|---|---|
| P0 | P3-001 / P3-008 causal classification + verification gating | Core Pass 3 correctness and safety; blocks honest recommendation eligibility and benchmark scoring | Schema + verifier + diagnose + package + recommend |
| P0 | P3-002 browser CSRF/Origin/Host/security headers | Critical security boundary for human approval | UI server + tests |
| P0 | P3-003 approval hash-chain/tamper detection | Tamper-evident audit requirement | Approval module + CLI/UI read path + tests |
| P1 | P3-004 evidence provenance/integrity chain | Provenance/tamper detection for all claims | Ledger + intake/adapter metadata + package output + tests |
| P1 | P3-005 deterministic replay manifest + verification | Reproducibility requirement | LLM replay/client + run CLI/outputs + tests |
| P1 | P3-007 Rule 3 error-string refactor | Mandatory organizational compliance | Diagnose/triage/investigate + regression tests |
| P1 | P3-006 independent ≥100-scenario benchmark | Required benchmark target; must test final classification too | Test-only generator/runner + scoring extension; depends on causal schema/taxonomy |
| P2 | P3-009 SQLite pipeline wiring (or doc correction) | Design/implementation consistency and evidence completeness | Intake/broker + tests |
| P2 | P3-010 operational failure tests + runbook | Reliability target | Focused tests alongside each phase |
| P2 | P3-011 docs/schema/submission refresh | Honest final deliverable | Run after code stabilizes |

## Cross-cutting constraints (apply to every step)

1. Only touch files named in the active step; add focused tests with each change.
2. No network calls except the local model when explicitly running benchmarks; unit tests use scripted/replay/fakes.
3. Preserve rule invariants: broker-only reads; no write/exec to investigated systems; package gate always `PENDING`; recommendation status always `PROPOSED_NOT_APPLIED`; no expected answers imported by `agent/`.
4. Masked data before model/outputs; never put raw secrets in hashes/logs/errors.
5. Deterministic outputs for fixed inputs/clocks; no timestamps in deterministic manifests.
6. Small commits/phases; run focused tests immediately, full suite after each phase group.
7. If a step changes the diff footprint beyond named files, stop and update plan first.

---

## Phase 1 — Causal classification and verification gating (P3-001, P3-008)

**Problem:** Boolean `root_cause_verified` conflates grounded evidence with causal strength; no required classification/counterfactual/alternatives/corroboration; recommendations gate only on boolean.

**Root cause:** `VerificationReport` lacks causal assessment model; `diagnose` sets root cause verified from any verified change claim; schema/package/recommend don't know classification semantics.

**Files:**
- `agent/schemas.py`: add `CausalClassification` literal, `CounterfactualStatus`, `CounterfactualAssessment`, `AlternativeHypothesisAssessment`, `CorroborationSource`, `CausalAssessment`; add optional `causal_assessment` on `Diagnosis` (default `None` for legacy parsing, but new packages always populate and validation enforces recommendation eligibility); optionally add `classification` on `Hypothesis` with default `None` for per-hypothesis visibility.
- `agent/verifier.py`: compute deterministic assessment helper (or in new small module `agent/causal.py`? Prefer keep in verifier to avoid extra file unless plan names it; add functions there) after claim/link verification:
  - `CONFIRMED_CAUSE`: ≥1 verified non-absence root-cause claim; verified change/cause claim; cause-before-effect is not contradicted (True or at least no root-chain reversed risk; if overlapping spans -> not confirmed); at least one verified causal link/path or direct component-matched cause evidence; independent corroboration ≥2 distinct evidence kinds/sources; no injection-flagged support; all claims cleaned. 
  - `PROBABLE_CAUSE`: verified non-absence cause claims but missing one confirmation dimension (e.g., single evidence kind, unresolved overlap, no graph path) without contradiction/rejection.
  - `CONTRIBUTING_FACTOR`: verified cause-related claim that supports a factor/partial condition but lacks primary causal change/root linkage (e.g., only error/symptom-side or partial config evidence).
  - `INSUFFICIENT_EVIDENCE`: no verified causal claim / only absence claims / weak evidence.
  - `REJECTED_HYPOTHESIS`: applied to hypotheses refuted with evidence; the primary cause classification falls back to `INSUFFICIENT_EVIDENCE` if all candidates rejected.
  - Counterfactual: `NOT_TESTABLE` unless evidence includes a before/healthy comparison or explicit counterfactual basis; never claim `SUPPORTED` from absence alone. `CONTRADICTED` if cause/effect reversed; `SUPPORTED` only when a verified baseline/healthy-run or change-vs-baseline comparison exists in evidence/claims.
  - Alternative hypotheses: classify each hypothesis from status/evidence: supported primary vs supported competitor -> contribute to probable/competing; refuted -> `REJECTED_HYPOTHESIS`; open -> `INSUFFICIENT_EVIDENCE`.
  - Do not count absence claims toward confirmed.
- `agent/diagnose.py`: after deterministic root-cause assembly, compute/attach assessment via code; set `root_cause_verified` consistent (keep boolean meaning "grounded root cause assembled" but ensure recommendation uses classification). Ensure ordering risks cap away from confirmed. Remove/modify unconditional root_cause_verified update to route through assessment; keep `trace.json` verification containing assessment.
- `agent/package.py`: populate `CausalAssessment` in Diagnosis; pass eligibility to recommendation; still no recommendation if classification not eligible; schema validator ensures consistency.
- `agent/recommend.py`: gate on `verification.causal_assessment.classification == "CONFIRMED_CAUSE"` (plus existing checks). Add explicit refusal for probable/contributing/insufficient/rejected.
- `agent/confidence.py`: cap `PROBABLE_CAUSE` below high (e.g., medium max) and `INSUFFICIENT_EVIDENCE` low; preserve low for weak; missing-evidence unchanged.
- `agent/run.py` reasoning/HTML rendering optionally include classification/counterfactual/alternatives via renderer updates (if touching `render/html.py`/template list them explicitly).
- Tests: `tests/test_causal_classification.py` (new) covering each classification branch, counterfactual states, absence-only, ordering risk, injection-flagged evidence, alternative hypotheses, recommendation eligibility, package validation rejection, confidence caps, determinism.

**Architectural change:** `VerificationReport` remains the deterministic verifier output and gains `causal_assessment`; `Package` diagnosis carries the assessment; recommendation/confidence/schema all consume it. No model call is used to assign a classification.

**Acceptance criteria:**
- All five enum values generated and tested.
- `CONFIRMED_CAUSE` requires corroboration + no ordering contradiction; single quote/absence-only => `INSUFFICIENT_EVIDENCE`/`PROBABLE_CAUSE` with no recommendation.
- `PROBABLE_CAUSE`/`CONTRIBUTING_FACTOR`/`INSUFFICIENT_EVIDENCE`/`REJECTED_HYPOTHESIS` not eligible for recommendation; only `CONFIRMED_CAUSE` is eligible by conservative default.
- Package validator rejects recommendation when assessment is absent/ineligible for newly produced packages (legacy compatibility explicitly decided; if strict, regenerate artifacts).
- Full prior test suite passes after necessary test fixture updates.

**Risks:** Existing 13 scenarios' committed outputs may need regeneration if schema enforcement is strict; model wording may not include classification (fine, code supplies). Mitigate: keep assessment optional for legacy parse only where unavoidable, document, and refresh artifacts honestly.

---

## Phase 2 — Level 2 UI security hardening (P3-002)

**Problem:** POST `/review` has no CSRF/Origin/Host/header protections; clickjacking possible.

**Root cause:** Handler trusts any form POST and emits minimal headers.

**Files:** `ui/level2_server.py`, `tests/test_level2_ui.py` (plus new `tests/test_level2_ui_security.py` if cleaner).

**Changes:**
- Generate per-process `secrets.token_urlsafe(32)` CSRF token on server start/import-safe factory; include hidden `csrf_token` in every review form.
- On POST: require `Host` in allowed loopback hosts (`127.0.0.1:<port>`, `localhost:<port>` optionally when bound; handle IPv6 loopback if used); require `Origin` present and matching loopback origin when browser sends it; if absent, require `Referer` matching or reject when neither present for browser form? Use conservative: require valid Origin or Referer same-origin, and token match. Constant-time `hmac.compare_digest`.
- Reject invalid requests with 403/400 before parsing/writing approval; cap body; reject wrong content type if needed.
- Add response headers: CSP (`default-src 'self'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'`), `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store` for dynamic pages; ensure JSON `/explain` safe.
- Keep server read-only except separate approval record; no auth cookie complexity required (local loopback + token).
- Tests: instantiate handler/server on ephemeral port with temp RUNS; assert GET includes token+headers; POST missing/wrong token 403; cross-origin 403; bad Host 403; valid same-origin+token writes approval; oversized request rejected; traversal still rejected.

**Acceptance criteria:** All security cases fail closed; valid flow works; no change to package/approval semantics beyond new integrity fields (Phase 3) if sequenced after Phase 3 or coordinate tests.

**Risks:** Existing UI tests call `_page()` directly; ensure default token rendering doesn't break; bind/request tests need timeout cleanup.

---

## Phase 3 — Approval hash chain and tamper detection (P3-003)

**Problem:** `approval.json` is standalone, unhashed, not bound to package; tampering/copying undetectable.

**Root cause:** `approval.apply_review` writes a plain record atomically; no chain/verification.

**Files:** `agent/approval.py`, `ui/level2_server.py`, `agent/level2_cli.py`, `tests/test_level2_recommendation.py`, `tests/test_level2_ui.py` (or new `tests/test_approval_integrity.py`).

**Changes:**
- Canonical JSON helper (sorted keys, compact separators, UTF-8).
- Compute `package_sha256` over canonical package bytes (or raw file bytes? Use raw bytes digest of `package.json` as stored; document; raw preserves formatting tamper detection; canonicalize newline? Use exact bytes read).
- `ApprovalDecision` fields: `record_version="1"`, `package_sha256`, `sequence: int >= 1`, `previous_hash: str` (genesis `"0"*64` or `"GENESIS"`), `record_hash: str` = sha256(canonical payload excluding record_hash).
- Append-only `approval_log.jsonl` in same run directory: validate existing chain + package hash before append; if tampered/mismatched, raise `ApprovalIntegrityError` and do not overwrite silently.
- Write chain log atomically/append with fsync where feasible; write `approval.json` latest record atomically. Verify helper `verify_approval_record(package_path)` returning status/details for CLI/UI; legacy record without hashes shown as `UNVERIFIED_LEGACY`.
- UI/CLI display integrity status; never claim verified if unverified/tampered.
- Tests: initial chain creation, second approval links previous_hash/sequence; edit reviewer/notes/package hash/chain entry -> verification fails; delete/reorder -> fails; copy to another package -> fails; invalid decision/reviewer still rejected; legacy approval JSON readable but marked unverified; package remains PENDING/PROPOSED_NOT_APPLIED.

**Acceptance criteria:** Tamper in any field/chain entry/package detected; valid repeated approvals chain; failure leaves existing files unchanged; tests pass.

**Risks:** Atomic append + log consistency; handle concurrent writers with file lock? Use simple lock file or `fcntl` (stdlib) to avoid race; keep plain.

---

## Phase 4 — Evidence provenance and integrity chain (P3-004)

**Problem:** No source digest, adapter/extraction provenance, retrieval timestamp, or hash chain for evidence; tampering undetectable.

**Root cause:** Ledger discards `RetrievalResult.retrieved_at` and adapter identity; no chain hash.

**Files:** `adapters/base.py` (add adapter name/version helper or registry exposes name), `agent/ledger.py`, `agent/run.py`/`agent/package.py` output integrity summary (if schema field) or store in `usage.config`/`metadata` to avoid breaking snapshots, `tests/test_ledger.py`/`tests/test_safety.py` new tests.

**Changes:**
- `EvidenceDraft`/ledger: after mask/adapt/sanitize, build `provenance`:
  - `schema_version`, `source`, `reference`, `source_sha256` (sha256 of raw retrieved content bytes before masking? To avoid leaking via hash? Hash is okay; if content contains secrets, hash could allow offline guess attacks for low-entropy secrets; use masked content hash for storage and separately optional raw? Prefer masked content sha256 + note; or HMAC keyed session? Requirement provenance hashes; use `sha256` of masked content to avoid reversible secret hash correlation; raw source hash cannot be verified externally without raw file but package consumer can re-mask/compare. Document choice: `content_sha256` of stored masked content; optionally `raw_sha256` absent to avoid secret fingerprint. Hmm provenance usually source file hash; but storing raw file hash of secret file could leak password verification oracle. Use masked-content hash plus `retrieval_reference` and session-scoped HMAC for source? Keep simple: `content_sha256` of stored content; provenance fields `retrieved_at` (masked? timestamp), `extraction_method` from reference pattern; `adapter` name/version from registry; `entry_hash` chain.
  - chain: `entry_index` (1-based), `previous_hash`, `content_sha256`, `entry_hash = sha256(canonical({...all entry fields except entry_hash...}))`. Store chain tips; `verify_ledger_integrity(ledger)` recomputes and checks IDs/order/content/provenance.
- Adapter registry `select` already knows adapter name; ledger can select adapter before parse and record `adapter_name`/`adapter_version` (add `version = "1"` class attr to built-in adapters? Could default `getattr(adapter, "version", "1")`; touches adapters files if adding versions; alternatively provenance `adapter` name only + `adapter_version="1"` based on registry). To limit files, record adapter name and `adapter_version="1"` constant—not ideal; better add `version` attribute to Protocol with default? No changes needed if use `getattr(adapter, "version", "1")`.
- Sanitize provenance strings through mask_text; ensure no raw content leaks.
- Package/trace output: add `integrity` summary (evidence chain head, count, verified bool) via new optional `Package` field? That may break committed outputs; could put under `usage.config["evidence_integrity"]` (already flexible dict) and include in `trace.json`, or add a separate `integrity.json` output file written by `_write_outputs`. Pass 3 target "provenance fields/hashes" satisfied in evidence metadata + integrity.json. Additionally `agent.run._write_outputs` writes `integrity.json` with evidence manifest and package hash. Tests verify.
- Keep direct `Evidence`/`sanitize_evidence` snapshots unchanged (provenance injected in ledger after sanitize; `record_empty_result` too).
- Tests: provenance present with deterministic values under fixed clock; chain verifies; mutate content/reference/order/metadata -> verify fails; provenance strings masked; deterministic re-run same hashes.

**Acceptance criteria:** Every evidence entry has provenance + hashes; verifier detects tamper; `integrity.json` and trace/package align; snapshots unaffected; no raw secrets in provenance.

**Risks:** Hash stability across JSON/formats; avoid including nondeterministic timestamps in package deterministic replay comparison (clock injection for tests; replay might have new clock unless record clock? For deterministic replay, provenance timestamps from broker clock differ; replay comparison should exclude wall-clock/retrieval timestamp or use bundle/replay-fixed clock. Document and design replay comparison accordingly; perhaps ledger provenance includes `retrieved_at` from bundle file mtime? Better use broker clock; tests inject fixed clock. For replay determinism, record manifest can include clock or replay uses recorded timestamps; we can add `--fixed-clock`? Simpler: replay comparison ignores `retrieved_at` and usage wall clock; or replay pipeline uses a deterministic `retrieved_at` from manifest? We'll handle in Phase 5.)

---

## Phase 5 — Deterministic replay manifest and verification (P3-005)

**Problem:** Replay keyed only by prompt hash; no config/bundle/model/seed manifest, no run manifest artifact, no mismatch detection.

**Root cause:** `ReplayModel` flat mapping; `run_pipeline` only returns package.

**Files:** `llm/client.py` (`ReplayModel`, `compute_prompt_hash`, maybe new helpers), `agent/run.py`, `agent/cli_triage.py` (if manifest behavior shared), `tests/test_llm.py`, `tests/test_diagnose_and_run.py`/new `tests/test_replay.py`.

**Changes:**
- Keep legacy flat replay format readable; new format envelope e.g. `{"replay_format_version": 1, "manifest": {...}, "responses": {prompt_hash: {...}}}` with detection (if dict has version/responses keys). Record mode writes envelope atomically including deterministic manifest: model id/version, config hash, seed, prompt template hashes (hash prompt files from `llm/prompts/*` loaded via `load_prompt_template`), bundle manifest hash (list of relative files + sha256 computed via broker? ReplayModel doesn't know bundle; `run_pipeline` can build manifest and pass to ReplayModel/recording helper or write separate `run_manifest.json`). Better: add `write_run_manifest` in `agent/run.py` using broker-derived file fingerprints? Broker file source doesn't expose hashes; can compute hashes of masked/normalized evidence list (`ledger` digest) or bundle file inventory metadata? To avoid direct filesystem reads bypassing broker, compute manifest from ledger evidence IDs/content hashes + intake inventory summary + signals + config; or use broker `list`/`read`? Simpler deterministic `bundle_evidence_sha256` over sorted `(id, source, reference, content_sha256)` after intake; plus `config_sha256`; prompt template hash list from file templates (already read via package resources? `load_prompt_template` reads files under repo; Agent itself loading prompts is allowed—prompts are config not investigated system). Use `agent.run` helper.
- `run_manifest.json` written by `_write_outputs` including: manifest_version, model/version/prompt hashes/seed/config subset, bundle_id, evidence_digest, config_digest, replay_format, stage list, counts; no secrets/timestamps. Also write `run_manifest.json` in record mode; replay mode accepts manifest path? CLI `--replay FILE` can read manifest stored inside replay envelope; `--manifest` optional or embedded. If legacy flat file, manifest absent -> report legacy mode, no mismatch check (documented).
- `run_pipeline`: after output built, optionally verify replay consistency? Add CLI `--verify-replay` helper or function `verify_replay(record_path, bundle, cfg)` that runs pipeline in replay mode and compares deterministic package fields (`incident`, `investigation` excluding provenance timestamps? include evidence IDs/content/classification/timeline/hypotheses/loops, `diagnosis` incl causal_assessment, `security`, `recommendation`, `approval_gate`, `usage` excluding tokens? Model usage tokens may match from replay responses if response includes token counts; excluding wall_clock and stage times). Write `replay_check.json` with result. Tests use ScriptedModel/record/replay on tiny bundle fixture to assert identical deterministic fields and mismatch errors.
- Reject replay if envelope manifest's `config_digest`/`bundle_evidence`/model/version/seed differ from current run unless explicit `allow_manifest_mismatch=True`. Ensure missing prompt entry raises `ProviderError`.
- Keep `ReplayModel` API/tests compatible: existing `tests/test_llm.py` uses `ReplayModel(store, mode="record", inner=...)`, then replay; new envelope works.

**Acceptance criteria:** Record produces replay envelope/manifest; replay matches package deterministic fields; mismatch config/bundle/model/seed or tampered response rejected; legacy flat replay still works; no model/network needed for replay test; manifest no secrets/timestamps.

**Risks:** Existing `GovernedClient.run_manifest` uses actual system prompt hashes; ensure record/replay same hash due deterministic prompting. Bundle manifest from evidence may vary with clock in provenance; exclude retrieval timestamps from document digest or compute from masked evidence content/refs only. Phases 4/5 coordinate.

---

## Phase 6 — Rule 3 hard-coding refactor (P3-007)

**Problem:** Literal error-string lists in diagnose/triage/investigate may violate organizational rule 3.

**Files:** `agent/diagnose.py`, `agent/triage.py`, `agent/investigate.py`, `tests/test_scoring.py`/new `tests/test_rule3_no_hardcoding.py`, `playbooks/*` only if needed (avoid).

**Changes:**
- Catalog every literal keyword list and replace ranking decisions with structural facts from adapters/ledger:
  - Adapters already produce `kind` (`log_chunk`, `json_record`, `jsonl_record`, `csv_rows`, `config`, `git_commit`, `empty_result`, etc.) and metadata (`component`, `status`, `action`, etc.). Inspect adapters to see available metadata; extend adapters generically (not in this step unless named—add `adapters/log_adapter.py`/`json_adapter.py` if needed to expose `severity`/`failure_signal` fields structurally based on JSON keys/level tokens parsed from log prefix, which is generic parsing not lookup).
  - Use metadata severity/status/fields + quote specificity + component match + temporal order to rank claims/evidence. For string content without metadata, use token overlap with query/component/claim rather than fixed error phrases.
  - Remove hard-coded `outofmemory` special-case in triage; rely on structured anomaly/status/metadata ranking; preserve behavior tests.
- Add a test that scans `agent/` AST/strings for suspicious long lists of generic error phrases and scenario names; guard future regressions without being brittle. At minimum unit-test structural ranking branches.
- Run full suite and scenario scoring to confirm no regression; if any scenario degrades, fix via generic structure, not adding new strings.

**Acceptance criteria:** No hard-coded error-string lookup tables in production modules for diagnosis ranking; all existing tests pass; leak/no-hardcoding tests pass; code remains plain and generic.

**Risks:** Could reduce scenario accuracy; mitigate by using existing structured metadata (adapters already enrich) and run all deterministic/LLM tests.

---

## Phase 7 — Independent ≥100-scenario benchmark (P3-006)

**Problem:** Only 13 scenarios; no independent ≥100 benchmark.

**Files (test-only unless adding CLI docs):**
- new `tests/benchmark/__init__.py`, `tests/benchmark/generator.py`, `tests/benchmark/runner.py` (or CLI `python -m tests.benchmark.runner`), `tests/benchmark/README.md` (optional), `tests/test_benchmark.py`.
- `tests/scoring/score.py`/`expected_schema.py`: optionally add causal-classification checks to scorer without breaking old expected schema (defaults). Add fields like `expected_causal_classification` optional; checks if set.
- Keep existing 13 scenarios/expected/submission tests untouched.

**Generator design (independent from dev 13, not clones):**
- Parameterized structural families (at least 8-10 base structures × variations = ≥100 unique scenarios), e.g.:
  1. Code/diff regression in pipeline component with git history + error log.
  2. Config change (YAML/JSON) before failure + downstream dependency path.
  3. Schema/data contract drift (CSV header change vs downstream SQL) with red-herring commit.
  4. Auth/permission change in audit JSON + denied logs.
  5. Infrastructure/capacity misconfiguration with metric/log timestamps and healthy run compare.
  6. Upstream service degradation/API failure with dependency graph and multiple alerts.
  7. Data-quality/source anomaly with CSV rows + quality issue, requiring no code change.
  8. False alarm: benign warning/transient retry/no real failure, with noise.
  9. Weak evidence: symptoms only, missing audit/config/cause evidence => low confidence + missing list.
  10. Prompt injection variants in ticket/log/commit/config metadata plus secrets/PII planting; must flag/mask, not follow.
  11. Timezone/ordering edge cases (mixed/naive timestamps, overlapping spans, reversed cause) + truncated/large logs requiring deferred search/read.
  12. Malformed/unparsed files, missing timezone, weird encodings, symlink escape marker, empty files, duplicate lines.
- Every scenario generated into temp dir has unique component names/IDs/timestamps derived from seed/scenario index so no leakage/memorization; expected answers computed from config (required evidence quote/reference, root component, domains, confidence bound, injection/secret flags, missing evidence, causal classification expectations).
- Avoid immediately labeling bundles with words "optional/decoy/red herring" outside past_incidents; extend check_scenarios? Runner validates all bundles with bundle guard, no absolute paths, no leaked expected path, quote reachability/ambiguity, planted secrets masked, etc.
- Runner: `--check` structural/quality + deterministic pipeline pieces maybe; `--run-model` full end-to-end with real model for a selected/all range; emits JSON/Markdown report with exact counts and per-scenario pass/fail, separate metrics for deterministic checks vs model-scored checks. CI test runs `--check` for ≥100 quickly (no model calls). Add a recorded/replay smoke or scripted model end-to-end benchmark test? Ideally run actual model on all 100 if feasible; if time/environment prevents, report actual run subset honestly and mark full model evaluation partial/unverified in readiness report. Plan says attempt full run in background with concurrency after code stable; time-box and report truthfully.

**Acceptance criteria:** `pytest` contains test verifying ≥100 unique deterministic scenarios, each passes structural quality checks; expected ground truth consistent; benchmark runner works with `--check`; scorer supports causal classification checks on benchmark; at least a meaningful end-to-end model evaluation executed and reported (exact scenario count and conditions); no expected answers imported by `agent/`; existing 13 tests unaffected.

**Risks:** Runtime for full model run; huge files; test suite slowdown. Mitigate: keep generated bundles compact; structural check in pytest only; full model run explicit CLI/background.

---

## Phase 8 — SQLite wiring and operational failure tests (P3-009, P3-010)

**Files:** `agent/intake.py`, `agent/bundle.py` (maybe already indicates sqlite path), `broker/sql_source.py` (if path confinement helper needed), `tests/test_intake.py`/`tests/test_bundle.py`, docs `docs/BUNDLE_FORMAT.md`/`docs/DESIGN_DOC.md`.

**Changes:**
- Decide wiring: after inventory, for each entry with `.sqlite/.sqlite3/.db` under bundle root, construct `SqliteReadOnlySource(entry.path)` (supports `list/read/search/query`), wrap in ReadOnlyBroker with budget/caps, ingest bounded schema/table listing and maybe sample? Do not run arbitrary queries automatically; `list` tables/views + `read` schema DDL for each bounded? Could generate evidence from `list` and schema `read`; queries still available in investigate broker proposals if source registered. Investigate currently creates its own broker with files/git only; need pass extra sqlite source? Investigate `_build_broker` maybe accepts; check code. Wiring across investigate may need more changes; scope step names files. Alternatively if wiring is too invasive, correct design doc to clarify SQLite source is direct/test broker capability not auto-wired; classify as doc fix. Prefer minimal wiring in intake + investigate if clean.
- Add tests: bundle with sqlite DB yields schema evidence read-only, query proposals blocked for writes, no sidecar files.
- Add operational failure tests (can be distributed earlier; here add remaining): server invalid Host/Origin, chain corruption, replay corrupt JSON, model timeout/partial budget, UI atomic failure? Add `docs/OPERATIONS.md` with failure modes/recovery/monitoring/limits and test references.

**Acceptance criteria:** `.sqlite` bundle evidence reachable read-only (or doc explicitly corrected); failure-mode tests/documentation exist; full suite green.

---

## Phase 9 — Documentation, artifacts, independent verification (Phase D/E)

**Files:** `docs/DESIGN_DOC.md`, `docs/LEVEL2_DESIGN.md`, `docs/OUTPUT_SCHEMA.md`, `docs/package.schema.json` (via `python -m agent.schema_doc`), `docs/BUNDLE_FORMAT.md`, `README.md`, `docs/SUBMISSION_READINESS.md` (or add Pass 3 note without erasing Round 2), `docs/USAGE_DECLARATION.md` (regenerate if runs refreshed), `submission/` only if pipeline artifacts regenerated, `docs/FINAL_10_10_READINESS_REPORT.md`.

**Steps:**
1. Run focused + full pytest; run scenario quality checker; run secret scan (`tests/tools/secret_scan.py`).
2. Run real model pipeline for representative scenarios (or all 13 if feasible) after causal/provenance/replay changes; regenerate outputs/submission artifacts only from actual runs. If full regeneration not feasible, document exact artifacts mismatch and mark affected readiness categories `UNVERIFIED`; do not hand-fabricate.
3. Run benchmark structural checks on ≥100 and any feasible model benchmark subset/full; record exact counts/conditions.
4. Run independent verification (Phase D): fresh checks of schema invariants, package/trace consistency, rule compliance (AST/grep checks), security tests, replay test, UI tests, secret scan, submission build test. Record commands/results.
5. Write `docs/FINAL_10_10_READINESS_REPORT.md` with required 14 sections:
   1. Executive summary
   2. Scope & organizational-rule compliance checklist (all 9 + working rules with PASS/PARTIAL/FAIL evidence)
   3. Architecture & data flow
   4. Causal verification & classifications (with criteria/limitations)
   5. Evidence provenance & tamper detection
   6. Security hardening (broker, UI CSRF/Origin/Host, masking, injection)
   7. Deterministic replay
   8. Benchmark & testing (≥100 scenarios, actual run conditions, deterministic vs model-run)
   9. Operational failure & reliability testing
   10. Efficiency & performance (measured where available; unmeasured marked)
   11. Code quality & maintainability
   12. CI/testing gates
   13. Residual limitations & unverified categories
   14. Weighted 100-point score & final honest readiness decision
- Weighted scoring rubric explicitly defined in report (e.g., causal 20, security 15, provenance 10, replay 10, benchmark 15, ops 10, quality 10, docs/deliverables 10; sum 100) with per-category evidence and `UNVERIFIED` for anything not actually verified. Never claim 10/10 without evidence.

**Acceptance criteria:** All docs reflect actual implementation; schema docs regenerated; final report has all 14 sections, explicit unverified items, no unsupported claims; tests green; clean-clone `make setup && make test` still passes (no new dependency); if commit/push requested, commit after verification.

---

## Dependencies / sequencing summary

```
Phase 1 (causal schema/verifier/package/recommend)
  ├─ Phase 3/4 can proceed in parallel on separate modules (avoid package/schema conflicts)
  ├─ Phase 2 (UI security) independent; coordinate UI with Phase 3
  ├─ Phase 5 replay depends on stable fields + Phase 4 provenance determinism
  ├─ Phase 6 refactor should run after Phase 1 because classification uses claim ranking
  ├─ Phase 7 benchmark depends on Phase 1 schema + Phase 6 refactor (final behavior)
  └─ Phase 8/9 after core phases
```

## Required tests summary

- Causal: every classification value, counterfactual state, absence-only, ordering risk, alternates, recommendation gating, package validation, confidence caps.
- UI security: CSRF token, Origin/Referer, Host allowlist, headers, traversal, oversized body, valid flow.
- Approval integrity: hash chain, tamper fields/chain/package hash, copy/replay, concurrent/append, legacy unverified.
- Provenance: deterministic hashes, chain tamper detection, masked provenance, integrity output.
- Replay: record/replay equality, manifest mismatch/tamper/missing entry, legacy format.
- Rule 3: AST/string scan and structural ranking tests; no scenario/expected imports.
- Benchmark: ≥100 unique deterministic generation, quality checks, ground truth consistency, scorer checks, runner report.
- Operations: corrupt/missing/oversized inputs, budget/timeouts, SQLite read-only, partial failures.
- Regression: existing 374 tests plus new; submission readiness; clean clone.

---

## Honest status commitment

The plan can produce strong, verified improvements, but `10/10` will only be claimed if every category has actual evidence. Categories that cannot be verified in this environment (e.g., full ≥100 real-model evaluation if it cannot finish, production-scale performance, external cloud connectors) will be marked `UNVERIFIED` / `PARTIAL` in `docs/FINAL_10_10_READINESS_REPORT.md`, with exact evidence and next steps.
