# Level 1 + Level 2 Submission Folder — Team EiGen

Deadline: 29 Dec 2026, 11:59 PM IST. Submit before 11:50 PM.

## Contents (FAQ Q68)

- [x] `docs/Team_EiGen_Presentation.pdf` + `.pptx` — 14-slide presentation covering Q66 sections 1–12 and implemented Level 1 + Level 2
- [x] `SOURCE_CODE.md` + `incident-agent-source.zip` — public repo link and archive
- [x] `docs/README.md` — repository README (Q71 headings) updated for Level 1 + Level 2
- [x] `demo/Team_EiGen_Final_Demo.mp4` — primary Pass 3 narrated 1920×1080 demonstration
- [x] `demo/Team_EiGen_Demo.mp4` — preserved Round 2 demo
- [x] `sample_incidents.zip` — 13 incident bundles (no expected answers, no `.env`, no real credentials; synthetic prompt-injection fixtures are clearly fake test data)
- [x] `generated_outputs/` — package.json/html, trace.json, usage.json, reasoning.md per scenario
- [x] `docs/DESIGN_DOC.md` + `docs/Technical_Design_Document.pdf` — 3-page design document (≤4 pages)
- [x] `docs/LEVEL2_DESIGN.md` — recommendation, risks, validation, rollback, approval gate and review interfaces
- [x] `docs/USAGE_DECLARATION.md` — models, version/digest, tokens, tool calls, wall time, external services
- [x] `docs/TEAMMATE_GUIDE.md` + `docs/SUBMISSION_READINESS.md` — team operation guide and final readiness checklist

## Before submitting

1. Confirm the model runs and outputs are current (`make check-model`, `make demo-all`), then build deliverables and run `make submission` (which finalizes the folder and zip).
2. Confirm repo is public: https://github.com/hayas1815/incident-agent (HTTP 200 verified).
3. Reviewer demo surfaces:
   - CLI: `.venv/bin/python -m agent.level2_cli list` and `explain outputs/runs/sql_error_dev/package.json`
   - Browser UI: `make level2-ui`, open `http://127.0.0.1:8787`
   - Review record: `.venv/bin/python -m agent.level2_cli review outputs/runs/sql_error_dev/package.json approve --reviewer "Name"`
4. Confirm every package still shows `approval_gate.decision = "PENDING"` and a recommendation status of `PROPOSED_NOT_APPLIED` (or `null` for false alarm / weak evidence); no change is applied.
5. Upload `deliverables/Team_EiGen_Submission.zip` or the whole `submission/` folder to Google Drive; set sharing to **Anyone with the link — Viewer**.
6. Submit the Drive link on Unstop before 11:50 PM IST on 29 Dec 2026.
