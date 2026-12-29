# Submission Artifact Audit

**Audit date:** 2026-12-29
**Repository:** https://github.com/hayas1815/incident-agent
**Scope:** current source, tracked expanded `submission/`, downloadable ZIP, presentation, and demo metadata/sample frames.

## Findings

### Confirmed package structure

- Downloadable ZIP passed CRC validation and contains 13 output packages, documentation, sample inputs, source archive, presentation and MP4.
- The PDF and PPTX each contain 14 slides.
- All 13 bundled packages retain `approval_gate.decision = PENDING`.
- The nested source archive excludes the outer ZIP and the MP4. The downloadable ZIP omits `JUDGE_QUESTIONS.md`.

### Important output errors

- `schema_change_dev` in the archived outputs still attributes a missing-field failure to an unrelated retry-config change and has a proposed recommendation.
- `large_log_sql_held` and `prompt_injection_dev` have incorrect root-component labels.
- Independent re-score is **178/180 dev checks and 53/54 held-out checks**; root-cause/component checks pass **8/10 and 2/3**. These are not causal-accuracy rates; there are only three held-out cases.
- The source now contains a generic field-specific guard that downgrades unlinked missing-field causes to `PROBABLE_CAUSE` and suppresses recommendations. Scripted integration tests pass. The model-generated packages have not been regenerated after that change.

### Test/runtime limits

- 50 targeted tests pass, including field-cause, no-hardcoding, scoring and diagnosis tests.
- The full pytest suite is not verified in this Windows/Python 3.10 environment; collection is blocked by the Unix-only `fcntl` import. The project targets Python 3.11/3.12.
- No local Ollama server was available; the 13 current packages were re-scored, not rerun through the model.

### Demo

- MP4 is valid H.264, 1920×1080, 30 fps with AAC mono audio; duration is **314.296 s (5:14)**.
- Sampled frames show narrated cards, package screenshots, integrity/replay, and an old verification card with historical `427`/`99/99` figures. It is an artifact walkthrough, not a fresh live CLI/browser recording.
- The official video-duration limit was not independently verified. If the limit is 3 minutes, this version is too long.

## Decision

The archive is structurally valid and the known output errors are disclosed, but the submission should **not** be described as perfect or fully current. A clean final release requires rerunning all 13 incidents with the field guard on a supported model environment, reviewing the new traces/packages, and rebuilding the ZIP/deck. The MP4 should also be refreshed or its historical verification scene explicitly scoped.
