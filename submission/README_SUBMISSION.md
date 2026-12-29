# Team EiGen — Incident Intelligence Agent Submission

**Project:** Incident Intelligence Agent — SHAASTRA 2027 Self-Healing Platform
**Team:** Karthika I · Keerthanadevi Murugan · Deepan Ananda Kumar A · Hayagreevan K  
**Repository:** https://github.com/hayas1815/incident-agent

This is the expanded submission folder in the repository. The separate downloadable archive is `deliverables/Team_EiGen_Final_Submission.zip`; its internal layout is documented at `deliverables/README_SUBMISSION.md`.

## Expanded-folder contents

| Deliverable | Path from this folder |
| --- | --- |
| Presentation | `docs/Team_EiGen_Presentation.pdf`, `docs/Team_EiGen_Presentation.pptx` |
| Source reference | `SOURCE_CODE.md`; full source is in the public GitHub repository and the downloadable ZIP |
| Demo | `demo/Team_EiGen_Final_Demo.mp4` |
| Synthetic inputs | `sample_incidents.zip` |
| Generated packages and traces | `generated_outputs/<scenario>/` |
| Design, usage, operations, schema docs | `docs/` |
| Submission status and limitations | `docs/SUBMISSION_READINESS.md`, `FINAL_RELEASE_REPORT.md`, `FINAL_PACKAGE_VALIDATION.md` |

## Safety

All included packages are read-only investigations and end with `approval_gate.decision = PENDING`. Proposed recommendations are not applied automatically.

## Evaluation status and known errors

The archived packages were not regenerated after the latest field-specific safeguard was added to the source. Manual review of the currently included outputs found three errors: `schema_change_dev` blames a retry configuration change instead of the `customer_id` → `cust_id` field mismatch, while `large_log_sql_held` and `prompt_injection_dev` have incorrect root-component labels. The new code downgrades a missing-field diagnosis to `PROBABLE_CAUSE` and suppresses recommendations unless the cited change evidence links to that field. Do not assume this fix is reflected in the included model-generated packages.

The package scorer reports 178/180 development checks and 53/54 held-out checks (8/10 and 2/3 root-cause/component checks). These are phrase/component checks, not causal accuracy. The held-out set has only three cases. See `docs/SUBMISSION_READINESS.md` for test and environment limitations.
