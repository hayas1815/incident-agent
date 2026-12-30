# Team EiGen — Level 1 + Level 2 Submission

**Project:** Incident Intelligence Agent — Self-Healing Platform (SHAASTRA 2027 · IITM FedEx SMART Center Hackathon)  
**Team:** Karthika I · Keerthanadevi Murugan · Deepan Ananda Kumar A · Hayagreevan K  
**Repository:** https://github.com/hayas1815/incident-agent  
**Model:** local Ollama `qwen3.5:4b` (temperature 0, fixed seed), read-only broker, PENDING human gate

## Archive contents

| Deliverable | Path in this archive |
| --- | --- |
| Submission overview and README | `README.md` |
| Presentation (PDF + PPTX) | `Presentation/Team_EiGen_Presentation.pdf`, `Presentation/Team_EiGen_Presentation.pptx` |
| Source code | `Source_Code_Reference/incident-agent-source.zip`; `Source_Code_Reference/SOURCE_CODE.md` |
| Demo video | `Demo/Team_EiGen_Final_Demo.mp4` |
| Demo review and caveats | `Documentation/FINAL_VIDEO_REVIEW.md` |
| Sample inputs (13 synthetic bundles) | `Sample_Incidents.zip` |
| Generated outputs | `Generated_Outputs/<scenario>/` (13 fresh packages) |
| Approval packages | `Approval_Packages/` |
| Reasoning traces | `Reasoning_Traces/` |
| Technical design | `Documentation/Technical_Design_Document.pdf`, `Documentation/DESIGN_DOC.md` |
| Level 2 design | `Documentation/LEVEL2_DESIGN.md` |
| Usage declaration | `Documentation/USAGE_DECLARATION.md` |
| Operations and output schema | `Documentation/OPERATIONS.md`, `Documentation/OUTPUT_SCHEMA.md`, `Documentation/package.schema.json` |
| Team guide and checklist | `Documentation/TEAMMATE_GUIDE.md`, `Documentation/SUBMISSION_CHECKLIST.md` |
| Compliance matrix and form answers | `Documentation/FINAL_DELIVERABLE_COMPLIANCE_MATRIX.md`, `Documentation/SUBMISSION_FORM_ANSWERS.md` |

## Safety

Every package ends at the human approval gate (`approval_gate.decision = PENDING`). A recommendation, when present, is `PROPOSED_NOT_APPLIED`; no change is applied automatically. Read-only broker: no shell, no mutation tools, egress disabled. Injection attempts are flagged and masked; secrets are masked before model calls and in outputs.

## Evaluation results (fresh runs, local Ollama `qwen3.5:4b`)

All 13 scenarios were regenerated with the real local model and scored against `tests/expected/*.json` with the independent scorer (`python -m tests.tools.score_runs`):

| Split | Scenario checks | Root-cause/component | Gates PENDING |
| --- | --- | --- | --- |
| dev (10) | 180/180 | 10/10 | 10/10 |
| held-out (3) | 54/54 | 3/3 | 3/3 |
| total | 234/234 | 13/13 | 13/13 |

Confidence: no package is HIGH (0/13); wrong-high-confidence = 0. All recommendations are `PROPOSED_NOT_APPLIED` when present; none are applied.

These are phrase/component checks against expected-answer files — **not** a measure of full causal accuracy.

## Known limitations

- The scorer checks configured phrase presence and root-component labeling, not logical entailment or full causal correctness.
- The all-scenario check totals must not be presented as proof of correct diagnoses.
- Deadline listed by the team (29 Dec 2026 11:59 PM IST) has passed; late-submission status is unresolved.
