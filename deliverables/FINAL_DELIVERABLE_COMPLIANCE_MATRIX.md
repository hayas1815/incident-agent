# Final Deliverable Compliance Matrix — Team EiGen

**Repository:** https://github.com/hayas1815/incident-agent
**Submission artifact:** `Team_EiGen_Final_Submission.zip`
**Audit date:** 2026-12-29

## Package contents

| Deliverable | Exact path inside the archive | Status |
| --- | --- | --- |
| Overview / README | `README.md` | Included |
| Presentation | `Presentation/Team_EiGen_Presentation.pdf`, `.pptx` | Included; both contain 14 slides |
| Source archive | `Source_Code_Reference/incident-agent-source.zip` | Included; excludes the outer submission ZIP and demo MP4 |
| Submission notes | `Documentation/README_SUBMISSION.md`, `Documentation/SUBMISSION_CHECKLIST.md`, `Documentation/SUBMISSION_FORM_ANSWERS.md` | Included; archive paths corrected |
| Demo | `Demo/Team_EiGen_Final_Demo.mp4` | Included; 5:14 narrated artifact walkthrough, not a fresh live run |
| Demo review/caveats | `Documentation/FINAL_VIDEO_REVIEW.md` | Included |
| Demo review/caveats | `Documentation/FINAL_VIDEO_REVIEW.md` | Included |
| Sample incident inputs | `Sample_Incidents.zip` | Included |
| Generated packages | `Generated_Outputs/<scenario>/` | 13 scenarios included |
| Approval packages and reasoning traces | `Approval_Packages/`, `Reasoning_Traces/` | Included |
| Design, usage, operations, schema docs | `Documentation/` | Included |

## Evaluation and limitations

The 13 packaged runs were re-scored against the expected-answer files with the independent scorer after strengthening field-level and root-component checks:

- Development scenarios: **178/180 checks**, including **8/10 root-cause/component checks**.
- Held-out scenarios: **53/54 checks**, including **2/3 root-cause/component checks**. The held-out sample has only three scenarios.
- Manual review found three errors: `schema_change_dev` asserts the retry-config change instead of the `customer_id` → `cust_id` rename; `large_log_sql_held` and `prompt_injection_dev` have incorrect component labels.
- The source now downgrades missing-field causes when verified change evidence does not link to the field. The archived output packages predate this safeguard and still contain those errors; they were not regenerated because no local Ollama server is available.
- Phrase matching is not a causal-accuracy measurement. The all-scenario check totals must not be presented as proof of correct diagnoses.
- All 13 packages have a `PENDING` approval gate. Recommendations are not applied.
- No package is marked HIGH confidence (0/13), so zero high-confidence errors is not a meaningful calibration claim.

The separate historical 108-scenario benchmark in `Documentation/PASS3_READINESS_REPORT.md` is not the same evaluation as these 13 packaged outputs. The full pytest suite was not re-run in this Windows/Python 3.10 packaging environment. The focused scorer suite ran successfully: **36 passed**.

## Verification status

| Check | Result |
| --- | --- |
| PDF and PPTX slide count | 14 pages / 14 slides |
| Slide 9 root-cause wording | Correctly says the commit removed the `CAST` and the recorded run took about 69 seconds |
| Slides 12 and 14 | Correct 13-run denominators, layout, and limitations disclosure |
| Submission README paths | Match the archive's actual folder names |
| Private judge Q&A document | Not included |
| Nested source archive | Does not include the outer ZIP or demo video |
| Full pytest suite in this environment | Collection blocked by Windows-only `fcntl` incompatibility; project targets Python 3.11/3.12. Focused scorer suite: 36 passed |
| Hosted GitHub Actions run | Workflow exists; hosted execution not independently verified |
