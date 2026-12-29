# Submission Checklist — Team EiGen

## Expanded repository folder

- [x] `docs/Team_EiGen_Presentation.pdf` and `.pptx` — 14-slide deck
- [x] `SOURCE_CODE.md` and public repository link
- [x] `demo/Team_EiGen_Final_Demo.mp4` — H.264 1920×1080, 30 fps, AAC mono, 5:14
- [x] `sample_incidents.zip` — 13 synthetic incident bundles
- [x] `generated_outputs/` — 13 package/trace/usage sets
- [x] `docs/Technical_Design_Document.pdf`, `docs/DESIGN_DOC.md`, and Level 2 design
- [x] Usage declaration, operations guide, output schema, teammate guide, readiness note
- [x] `deliverables/Team_EiGen_Final_Submission.zip` — downloadable archive with its own README and exact path table

## Required reviewer disclosure

- The bundled outputs have not been regenerated after the field-specific causal guard was added to source.
- The currently bundled packages still contain three manually identified errors: `schema_change_dev` (wrong cause), `large_log_sql_held` and `prompt_injection_dev` (wrong component labels).
- Package checker results are 178/180 development and 53/54 held-out checks, not causal accuracy. There are only three held-out cases.
- The demo is 5:14 long and is primarily narrated cards/package screenshots, not a complete live run. Confirm the organizer's time limit before upload.
- The full test suite was not verified on this Windows/Python 3.10 machine; Python 3.11/3.12 is the project target and `fcntl` blocks full collection on Windows. Focused tests passed.

Before uploading, open the final PDF/PPTX and ZIP, confirm sharing permissions and portal limits, and keep the known-output caveat visible.
