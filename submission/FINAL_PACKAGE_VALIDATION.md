# Final Package Validation — Current ZIP

**Archive:** `deliverables/Team_EiGen_Final_Submission.zip`
**Size:** 21,338,517 bytes
**SHA-256:** `bac559ec943feb587822f36e7d2d331ad9cb9bfe0bd986fb8e68c490f32824cb`

## Structural checks

- ZIP CRC test: passed.
- The archive contains a root README, 14-slide PDF/PPTX, source reference/source archive, demo, sample inputs, documentation, and 13 generated-output directories.
- The source archive excludes the outer submission ZIP and the demo MP4.
- `JUDGE_QUESTIONS.md` is absent from the ZIP.
- The included packages retain `approval_gate.decision = PENDING`.

## Important caveat

The archive's existing model-generated outputs were not regenerated after the new field-specific safeguard. They still include the three disclosed manual-review errors (`schema_change_dev`, `large_log_sql_held`, `prompt_injection_dev`). The ZIP now includes the updated safeguard in its nested source archive and documentation describing that mismatch. It must not be presented as a fresh 13-case model run.

The demo is a 5:14 narrated artifact walkthrough, not a freshly recorded live CLI/browser run. Verify the organizer's time limit before upload.
