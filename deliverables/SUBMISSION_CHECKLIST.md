# Level 1 + Level 2 Submission Checklist — Team EiGen

Deadline listed by the team: 29 Dec 2026, 11:59 PM IST. Late-submission status unresolved.

## Contents of `Team_EiGen_Final_Submission.zip`

- [x] `README.md` and `Documentation/README_SUBMISSION.md` — overview and exact archive paths
- [x] `Presentation/Team_EiGen_Presentation.pdf` + `.pptx` — matching 14-slide deck
- [x] `Source_Code_Reference/SOURCE_CODE.md` + `Source_Code_Reference/incident-agent-source.zip`
- [x] `Demo/Team_EiGen_Final_Demo.mp4` and `Documentation/FINAL_VIDEO_REVIEW.md` (2:40 genuine live demo, local qwen3.5:4b)
- [x] `Sample_Incidents.zip` — 13 synthetic incident bundles
- [x] `Generated_Outputs/` — package JSON/HTML, traces, usage, manifests, and integrity records for 13 fresh scenarios (18/18 each)
- [x] `Approval_Packages/` and `Reasoning_Traces/`
- [x] `Documentation/DESIGN_DOC.md` + `Documentation/Technical_Design_Document.pdf`
- [x] `Documentation/LEVEL2_DESIGN.md`, `Documentation/USAGE_DECLARATION.md`, `Documentation/OPERATIONS.md`, and schema/reference docs
- [x] `Documentation/TEAMMATE_GUIDE.md`, `Documentation/SUBMISSION_READINESS.md`, `Documentation/SUBMISSION_CHECKLIST.md`, `Documentation/SUBMISSION_FORM_ANSWERS.md`
- [x] `Documentation/FINAL_DELIVERABLE_COMPLIANCE_MATRIX.md`
- [x] `Documentation/FINAL_VIDEO_REVIEW.md`

## Final checks

1. Inspect the final PDF and PPTX. Slides reflect fresh-run stats (180/180 dev, 54/54 held, 13/13 root-cause/component, all PENDING).
2. Open the final ZIP and verify the README paths match its actual directory names. Confirm `JUDGE_QUESTIONS.md` is absent and the nested source ZIP excludes both the outer submission ZIP and the demo video.
3. Confirm every package shows `approval_gate.decision = PENDING`; recommendations are `PROPOSED_NOT_APPLIED` when present and no changes were applied.
4. Confirm all 13 packages pass every scorer check (180/180 dev, 54/54 held).
5. Confirm the public repository and Drive sharing permissions before submitting.
6. Re-run `python -m tests.tools.score_runs` and `python -m pytest` before finalizing to verify no regression.
