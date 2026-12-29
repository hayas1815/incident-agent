# Team EiGen — Level 1 + Level 2 Submission

**Project:** Incident Intelligence Agent — Self-Healing Platform (SHAASTRA 2027 · IITM FedEx SMART Center Hackathon)  
**Team:** Karthika I · Keerthanadevi Murugan · Deepan Ananda Kumar A · Hayagreevan K  
**Repository:** https://github.com/hayas1815/incident-agent

## Archive contents

| Deliverable | Path in this archive |
| --- | --- |
| Submission overview and README | `README.md` |
| Presentation (PDF + PPTX) | `Presentation/Team_EiGen_Presentation.pdf`, `Presentation/Team_EiGen_Presentation.pptx` |
| Source code | `Source_Code_Reference/incident-agent-source.zip`; `Source_Code_Reference/SOURCE_CODE.md` |
| Demo video | `Demo/Team_EiGen_Final_Demo.mp4` |
| Demo review and caveats | `Documentation/FINAL_VIDEO_REVIEW.md` |
| Sample inputs (13 synthetic bundles) | `Sample_Incidents.zip` |
| Generated outputs | `Generated_Outputs/<scenario>/` |
| Approval packages | `Approval_Packages/` |
| Reasoning traces | `Reasoning_Traces/` |
| Technical design | `Documentation/Technical_Design_Document.pdf`, `Documentation/DESIGN_DOC.md` |
| Level 2 design | `Documentation/LEVEL2_DESIGN.md` |
| Usage declaration | `Documentation/USAGE_DECLARATION.md` |
| Operations and output schema | `Documentation/OPERATIONS.md`, `Documentation/OUTPUT_SCHEMA.md`, `Documentation/package.schema.json` |
| Team guide and checklist | `Documentation/TEAMMATE_GUIDE.md`, `Documentation/SUBMISSION_CHECKLIST.md` |
| Compliance matrix and form answers | `Documentation/FINAL_DELIVERABLE_COMPLIANCE_MATRIX.md`, `Documentation/SUBMISSION_FORM_ANSWERS.md` |
| Historical benchmark/readiness report | `Documentation/PASS3_READINESS_REPORT.md` (historical benchmark scope; current artifact addendum included) |

## Safety

Every package ends at the human approval gate (`approval_gate.decision = PENDING`). A recommendation, when present, is `PROPOSED_NOT_APPLIED`; no change is applied automatically.

## Evaluation caveat

The stricter root-cause/component checks pass on 8 of 10 development and 2 of 3 held-out packages, but they check configured phrases and component labels rather than full causal correctness. Manual review found a wrong root cause in `schema_change_dev`: the output blames a retry configuration change, while the incident evidence points to `customer_id` being renamed to `cust_id`. Manual review also found incorrect component labels in `large_log_sql_held` and `prompt_injection_dev`. Do not interpret the 8/10 + 2/3 scorer result as a causal-accuracy score. A field-specific safeguard is now present in the source, but the archived model-generated packages have not been rerun and still contain these errors because this environment has no local Ollama server.
