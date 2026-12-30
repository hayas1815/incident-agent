# Demo Video Review — Team EiGen

**Archive path:** `Demo/Team_EiGen_Final_Demo.mp4`  
**Repository file:** `deliverables/Team_EiGen_Final_Demo.mp4`  
**Submission copy:** `submission/demo/Team_EiGen_Final_Demo.mp4`

## Verified media

- MP4, H.264, 1920×1080, 30 fps; AAC stereo audio at 48 kHz.
- Duration: 160.0 seconds (2:40). Within a three-minute organizer limit.
- Narration: Windows SAPI neural text-to-speech (offline, not human-recorded).
- Frames: rendered from real local application outputs via headless Chrome.

## Content and currency

This is a **genuine live demo**, not a stale artifact walkthrough:

1. **Title / architecture** — how the agent works (read-only broker, hash-chained ledger, verifier, PENDING gate).
2. **Live CLI run** — `python -m agent.run outputs/incidents/sql_error_dev --record ...` executed against the real local Ollama `qwen3.5:4b` model; playback is accelerated, nothing is edited.
3. **Live result** — genuine stdout showing the verified root cause (removed `CAST` in `stg_orders.sql`, INT64 vs STRING mismatch) and medium confidence.
4. **Package review page** — the real `outputs/runs/sql_error_dev/package.html` screenshot with root cause, component, confidence, evidence counts, and `PENDING` gate.
5. **Integrity & replay** — SHA-256 evidence ledger verified; recorded-response replay reproduced the package with no mismatches.
6. **Honesty under pressure** — `schema_change_dev` downgraded to `PROBABLE_CAUSE` with no recommendation (field-cause guard); `weak_evidence_dev` returns "not determined", low confidence, and a missing-evidence list.
7. **Safety & prompt injection** — hostile ticket text flagged and quarantined, secrets masked, verdict from independent evidence.
8. **Human approval gate** — separate hash-chained approval record; package bytes unchanged; `PROPOSED_NOT_APPLIED`; gate stays `PENDING`.
9. **Closing** — all 13 scenarios regenerated with the real local model; every package ends at `PENDING`.

## Scoring basis

Numbers on the closing card come from `outputs/final_stats.json` (the exact packages in `outputs/runs/` scored against `tests/expected/*.json`):
- dev checks: 180/180; held-out checks: 54/54
- root-cause/component checks: 13/13
- all 13 gates: `PENDING`; wrong-high-confidence: 0

These are phrase/component checks against expected answers, **not** a measure of full causal accuracy.

## What is NOT in this video

- No historical 108-scenario benchmark figures.
- No claim that the model was run on a cloud endpoint.
- No claim that any remediation was applied.
