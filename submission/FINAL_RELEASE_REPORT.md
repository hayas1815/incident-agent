# Release Report — Team EiGen

**Repository:** https://github.com/hayas1815/incident-agent
**Branch:** `main`
**Release note:** Current source contains a field-specific causal safeguard; model-generated outputs have not been regenerated after that change.

## Current artifact verification

- Final ZIP CRC/path check: passed in the local review.
- PDF/PPTX: 14 slides each.
- Sample/generated output counts: 13 scenarios; all approval gates remain `PENDING`.
- Re-scored archived outputs: 178/180 development checks; 53/54 held-out checks. Root-cause/component checks: 8/10 dev and 2/3 held-out. These are phrase/component checks, not causal accuracy.
- Focused code tests: 50 passed, including field-cause guard integration, no-hardcoding, scorer and diagnosis tests.
- Full suite: not run successfully here; Python 3.10/Windows collection hits the Unix-only `fcntl` import. Supported project target is Python 3.11/3.12.

## Known packaged-output errors

1. `schema_change_dev` still contains the old unrelated retry-config confirmation/recommendation; the evidence indicates the required field is absent from the source header. New source logic downgrades this pattern to `PROBABLE_CAUSE` and suppresses the recommendation, but archived output was not regenerated because the Ollama endpoint was unavailable.
2. `large_log_sql_held` has an incorrect component label.
3. `prompt_injection_dev` has an incorrect component label.

Do not describe the archive as having perfect diagnoses or current fresh-model validation.

## Demo status

The delivered MP4 is H.264 1920×1080 at 30 fps, AAC mono, **314.296 seconds (5:14)**. Sampled frames show narrated title/workflow cards, package screenshots, integrity information and a verification card with historical test/benchmark figures. It was not regenerated after the new field guard and is not a freshly recorded live CLI/browser session. Confirm the official duration limit and refresh the video before any later resubmission.
