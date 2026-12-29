# Security and Safety Review — Current Source

**Review date:** 2026-12-29
**Scope:** code-level safeguards and submitted evidence. This is not an external penetration test or security certification.

## Controls present in source

- Investigation tools are read-only; database queries are SELECT-only and file/bundle access is bounded.
- Secrets and personal data are masked before model calls/output; incident content is treated as untrusted and injection-flagged evidence cannot support claims.
- Evidence quotes and IDs are verified against the ledger; provenance/integrity artifacts detect tampering of recorded evidence.
- Human approval is separate from investigation; proposals remain `PROPOSED_NOT_APPLIED` and package gates remain `PENDING`.
- A new generic field-error guard downgrades a missing-field cause to `PROBABLE_CAUSE` when verified change evidence does not link to the named field, preventing an unrelated change from producing a recommendation.

## Verification scope and limits

- 50 targeted tests covering the field guard, scorer, no-hardcoding rule and diagnosis paths passed in this environment.
- Full suite collection is blocked here by Python 3.10/Windows incompatibility with Unix-only `fcntl`; project target is Python 3.11/3.12.
- No local Ollama server was available, so the field guard was tested with a scripted end-to-end case but not run against all 13 model scenarios.
- The archived model-generated packages predate the guard and still contain three known errors. Do not treat the code change as a correction to those saved packages.
- Masking/injection detection remains pattern-based; no external penetration test, production load test or live cloud integration was performed.
