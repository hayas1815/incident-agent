# Level 1 + Level 2 Submission Checklist — Team EiGen

Deadline listed by the team: 29 Dec 2026, 11:59 PM IST. Target upload before 11:50 PM.

## Contents of `Team_EiGen_Final_Submission.zip`

- [x] `README.md` and `Documentation/README_SUBMISSION.md` — overview and exact archive paths
- [x] `Presentation/Team_EiGen_Presentation.pdf` + `.pptx` — matching 14-slide deck
- [x] `Source_Code_Reference/SOURCE_CODE.md` + `Source_Code_Reference/incident-agent-source.zip`
- [x] `Demo/Team_EiGen_Final_Demo.mp4` and `Documentation/FINAL_VIDEO_REVIEW.md` (5:14 artifact walkthrough; not a fresh live run)
- [x] `Sample_Incidents.zip` — 13 synthetic incident bundles
- [x] `Generated_Outputs/` — package JSON/HTML, traces, usage, manifests, and integrity records for 13 scenarios
- [x] `Approval_Packages/` and `Reasoning_Traces/`
- [x] `Documentation/DESIGN_DOC.md` + `Documentation/Technical_Design_Document.pdf`
- [x] `Documentation/LEVEL2_DESIGN.md`, `Documentation/USAGE_DECLARATION.md`, `Documentation/OPERATIONS.md`, and schema/reference docs
- [x] `Documentation/TEAMMATE_GUIDE.md`, `Documentation/SUBMISSION_READINESS.md`, `Documentation/PASS3_READINESS_REPORT.md`, and this checklist

## Final checks

1. Inspect the final PDF and PPTX. Slide 9 describes the removed SQL cast accurately; Slides 12 and 14 show the 13-package evaluation and disclose known errors.
2. Open the final ZIP and verify the README paths match its actual directory names. Confirm `JUDGE_QUESTIONS.md` is absent and the nested source ZIP excludes both the outer submission ZIP and the demo video.
3. Keep the known output errors disclosed: wrong root cause in `schema_change_dev`; incorrect component labels in `large_log_sql_held` and `prompt_injection_dev`. Phrase/component checks are not causal-accuracy evidence; archived outputs predate the field guard and were not rerun.
4. Confirm every package still shows `approval_gate.decision = PENDING`; recommendations are proposals only and no changes were applied.
5. Confirm the public repository and Drive sharing permissions before submitting.
