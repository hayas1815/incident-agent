# Operations and Failure-Mode Runbook

This document describes how to run `incident-agent` in normal and degraded
conditions, what limits and failure semantics are enforced, and how to inspect
or recover artifacts without breaking the read-only and approval invariants.
It complements `docs/DESIGN_DOC.md`, `docs/BUNDLE_FORMAT.md`, and
`docs/LEVEL2_DESIGN.md`.

## 1. Prerequisites and configuration

- Python **3.11+** with the project virtual environment installed (`make setup`).
- `git` on `PATH` for local repository history inspection.
- Default model: local Ollama at `http://127.0.0.1:11434` with `qwen3.5:4b`
  (configured in `config/llm.yaml`). No API keys are stored in the repository.
- Optional OpenAI-compatible endpoint: set `provider`, `base_url`, `model`,
  `api_key_env` (name of an environment variable, never the key value),
  `egress_enabled: true`, and explicit `allowed_hosts`.
- The default configuration has `egress_enabled: false`; remote calls fail
  closed unless explicitly enabled and allow-listed.

All investigated data flows through `ReadOnlyBroker`; the agent has no write,
execute, restart, deploy, or permission-change call. Every generated package
ends with `approval_gate.decision = "PENDING"` and any recommendation has
`status = "PROPOSED_NOT_APPLIED"`.

## 2. Normal operating commands

```sh
# Run one incident bundle (writes outputs/runs/<bundle-name>/)
.venv/bin/python -m agent.run outputs/incidents/sql_error_dev

# Local read-only review UI (http://127.0.0.1:8787)
.venv/bin/python -m agent.level2_server

# Explain an existing package
.venv/bin/python -m agent.level2_cli explain outputs/runs/sql_error_dev/package.json

# Record a separate human review decision (never applies a change)
.venv/bin/python -m agent.level2_cli review \
  outputs/runs/sql_error_dev/package.json approve \
  --reviewer "Reviewer Name" --notes "Validated in staging"

# Independent >=100-scenario benchmark
.venv/bin/python -m tests.benchmark.runner --list
.venv/bin/python -m tests.benchmark.runner --check
.venv/bin/python -m tests.benchmark.runner --run-model \
  --report-json outputs/benchmark/benchmark_report.json \
  --report-md outputs/benchmark/benchmark_report.md

# Full test suite
.venv/bin/pytest -q
```

The benchmark `--check` mode requires no model and validates structural quality
and ground-truth consistency. `--run-model` executes the real pipeline for the
selected subset; subset selections (`--family`, `--ids`, `--offset`, `--limit`)
are reported with their exact selected/completed counts and must not be
presented as full model coverage. `--resume` reuses results only when the
scenario selection and safe configuration digest match.

## 3. Resource limits and budgets

| Area | Limit | Behavior when exceeded |
| --- | --- | --- |
| Bundle traversal | `max_entries=5000`, `max_depth=16` | Stops traversal and records an inventory error |
| Per-file intake | `65,536` bytes (`DEFAULT_MAX_FILE_BYTES`) | Reads prefix, marks evidence truncated, defers file for search |
| Total intake | `1,048,576` bytes (`DEFAULT_MAX_TOTAL_BYTES`) | Defers remaining files/git/sqlite items with a reason |
| Intake broker calls | `200` (`DEFAULT_MAX_INTAKE_CALLS`) | Subsequent calls blocked by broker budget |
| Git history | 30 most recent commits (`log -p`) | Truncated history is recorded; deferred path remains searchable |
| SQLite sources | `max_sqlite_dbs=8`, `max_sqlite_tables=24` tables per DB | Extra DBs/tables are deferred with a cap reason |
| SQLite schema read | Per-call byte cap and table-row cap (`SqliteReadOnlySource`) | Content is capped/truncated; source is read-only `mode=ro` with `PRAGMA query_only=ON` |
| Investigation broker | `40` broker calls, per-call byte cap | Investigation stops with `PARTIAL` status and records the budget reason |
| Investigation model | Up to `5` hypothesis evaluations plus bounded loops | Stops evaluating and records a budget/model reason |
| Model governance | Wall-clock (default `900 s`), call, input-token, output-token budgets | Raises `BudgetExceeded`; pipeline degrades to a low-confidence fallback package with reason |
| Model context | `num_ctx` / `ContextTooLarge` checks | Fails closed for that call; deterministic fallback path is used |
| UI review form | `65,536` bytes body (`_MAX_FORM_BYTES`) | `400` response; no review written |
| UI package paths | Single safe identifier or `package.json` directly under `RUNS` | Traversal/outside paths rejected (`400`/`404`) |

`ReadOnlyBroker` audits every allowed, blocked, and errored call with masked
arguments. Blocked operations include unknown verbs, writes, disallowed SQL,
path escapes, oversized byte requests, and exhausted call budgets.

## 4. Bundle and intake failure modes

- **Unsupported or binary files** (`.xlsx`, `.pdf`, `.zip`, `.bin`, etc.) are
  inventoried with `parsed=False` and a reason; intake continues.
- **Escaping symlinks** are not followed (`"escaping symlink: not followed"`).
  SQLite symlinks resolving outside the bundle root are also rejected.
- **SQLite databases** are opened read-only through `SqliteReadOnlySource`
  (`mode=ro`, `PRAGMA query_only=ON`, progress timeout). Intake ingests the
  bounded table list and DDL schema under byte/table caps. No sidecar
  (`-wal`/`-shm`/`-journal`) writes are performed. A malformed or unreadable
  database is recorded in `IntakeReport.errors`/`unparsed`; intake does not
  crash. The investigation broker registers only the same confined read-only
  sources, and no arbitrary SQL query proposals are generated by the agent.
- **Malformed JSON/log/CSV chunks** are parsed tolerantly; adapters fall back to
  safe text chunks or empty results, and errors are recorded rather than
  aborting the run.
- **Oversized files** are partially read under the byte cap and listed in
  `deferred`; later targeted literal searches can retrieve late lines.
- **Missing signals/weak evidence** still produce a package with low confidence,
  explicit missing-evidence entries, no verified root cause, and no
  recommendation.

## 5. Model and provider failure modes

`GovernedClient` wraps every model call with egress checks, masking checks,
budget checks, response masking, and schema validation with one retry.

- **Provider timeout/connection error** raises `ProviderError`, caught by
  triage/investigation/diagnosis. The run continues with deterministic fallback
  content, low confidence, `model_fallback_reason`, and no unsafe
  recommendation. A run where the provider is unavailable is not a successful
  model evaluation; report it accordingly.
- **Invalid structured output** is retried once with a safe validation message
  that contains no secrets. A second failure raises `InvalidModelOutput` and is
  handled as a fallback reason.
- **Budget exhaustion** (`BudgetExceeded`) mid-run stops further model calls,
  leaves the package valid with `PENDING`, and records the reason in
  missing-evidence/fallback metadata.
- **Egress/masking violation** (`EgressBlocked`) fails closed before the request
  leaves the process.
- **No external calls by default:** the local model is loopback-only. For
  remote endpoints, require `egress_enabled: true`, exact `allowed_hosts`, and
  the API key only via the configured environment variable.

## 6. Evidence integrity and replay

- Every ledger entry carries provenance: retrieval source, retrieval reference,
  timestamp, extraction method, adapter name/version, content SHA-256 (of the
  masked stored content), chain position, previous hash, and entry hash.
- `verify_ledger_integrity()` recomputes the chain. Any content, metadata,
  reordering, or missing-provenance change fails verification. `integrity.json`
  in a run directory records the package and run-manifest SHA-256 values.
- Replay stores a versioned `ReplayModel` envelope with a response digest and
  run manifest (bundle evidence hash, config hash, seed, prompt hashes).
  Tampered envelopes, unsupported format versions, unreadable stores, and
  manifest mismatches fail closed unless `allow_manifest_mismatch=True` is
  explicitly requested. Legacy flat replay stores remain readable.
- Deterministic package payloads can be compared with `verify_replay(...)`,
  which reports exact mismatch paths.

## 7. Approval and review integrity

- Approval decisions are written separately from the package:
  append-only `approval_log.jsonl` records plus the latest mirrored
  `approval.json`. Each record binds `package_sha256` (exact package bytes),
  `sequence`, `previous_hash`, and `record_hash`, and is serialized with a file
  lock (`.approval.lock`).
- `verify_approval_record()` returns:
  - `verified`: package bytes, log chain, and mirrored latest record all match;
  - `missing`: no review written yet;
  - `unverified_legacy`: pre-Pass-3 standalone `approval.json` without hashes
    (readable, displayed as legacy, not trusted as verified);
  - `tampered`: malformed log/record, sequence gap, broken chain, package-byte
    mismatch, mirrored-record mismatch, or hash claim without a log.
- Appending a review to a tampered chain or mismatched package is rejected with
  `ApprovalIntegrityError`; the existing log is not overwritten.
- Do not hand-edit `approval_log.jsonl` or `approval.json`. If tampering is
  detected, preserve the artifacts for investigation and rerun from a clean
  package/review directory rather than repairing hashes in place.

## 8. Browser UI failure modes

`agent.level2_server` (implementation in `ui/level2_server.py`) is review-only;
there is no apply or mutation endpoint.

- **Host/Origin validation:** requests must use an allowed `Host` and a
  same-origin `Origin` or `Referer`; otherwise the server returns `403`.
- **CSRF:** review POSTs require the per-process CSRF token, compared in
  constant time; missing/invalid tokens return `403`.
- **Oversized bodies:** bodies above `_MAX_FORM_BYTES` return `400`.
- **Security headers:** responses include CSP, `X-Content-Type-Options:
  nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, and
  `Cache-Control: no-store`.
- **Corrupted package files:** the package list renders an “Unreadable
  package.json” card; `/explain/<id>` returns `404` instead of crashing.
- **Path traversal/outside paths:** package IDs are validated against a strict
  identifier pattern and paths are resolved under `RUNS` only.

## 9. Observability and artifacts

A pipeline run writes under `outputs/runs/<name>/`:

- `package.json` — validated package; schema in `docs/OUTPUT_SCHEMA.md` and
  `docs/package.schema.json`.
- `package.html` — autoescaped, no-JS review view.
- `trace.json` — investigation trace, broker audit log, verification details,
  final conclusion/confidence/missing evidence.
- `usage.json` — model/version/seed/prompt hashes, token counts, tool calls by
  source/phase, wall-clock timings, hardware/config metadata.
- `reasoning.md` — human-readable summary of the same facts.
- `run_manifest.json` — replay conditions and model manifest.
- `integrity.json` — ledger verification plus package/run-manifest hashes.
- `approval.json` / `approval_log.jsonl` — only after a human review is recorded.

Use `usage.json` and `trace.json` for incident diagnosis and audit. Never paste
raw secrets into tickets or logs; all source content is masked before storage
and model calls.

## 10. Recovery checklist

1. **Model/provider unavailable:** confirm Ollama is running and the configured
   model tag exists (`curl http://127.0.0.1:11434/api/tags`), or switch to an
   approved endpoint; rerun. Treat any fallback run as low-confidence and do
   not deploy remediation.
2. **Budget exhausted:** inspect `usage.json` stage timings and keys, reduce
   bundle size or raise the configured budget deliberately, then rerun. Do not
   bypass `approval_gate = PENDING`.
3. **Malformed/unparsed bundle files:** review `IntakeReport.unparsed` /
   `errors` in `trace.json`; replace/supply missing evidence. Do not edit the
   agent to special-case an incident.
4. **Integrity/tamper failure:** preserve the run directory, identify which
   artifact failed verification (`integrity.json`, replay check, approval
   verification), and regenerate from trusted inputs. Never rewrite hashes or
   approval logs to silence a verification failure.
5. **UI request rejected:** use a same-origin browser tab, refresh to obtain the
   current CSRF token, and keep review forms under the size cap.
6. **Benchmark interruptions:** rerun with `--resume` only with the same
   selection/config digest, and report the exact completed subset.

## 11. Out of scope / operational assumptions

- Local model latency and throughput are hardware-dependent; the default
  benchmark run is time-boxed (`--per-scenario-timeout`) and full coverage must
  be reported honestly.
- No live cloud connectors, automatic remediation, or background daemons are
  shipped.
- `SystemExit`/process crashes are not recovered in-process; restart the CLI/UI
  process. Stateful artifacts are written atomically where applicable
  (`integrity`/run manifests, benchmark reports, approval records).
