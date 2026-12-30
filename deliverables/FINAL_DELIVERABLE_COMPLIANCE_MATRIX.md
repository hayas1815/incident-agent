# Final Deliverable Compliance Matrix — Team EiGen

**Repository:** https://github.com/hayas1815/incident-agent  
**Submission artifact:** `Team_EiGen_Final_Submission.zip`  
**Model:** local Ollama `qwen3.5:4b`

## Package contents

| Deliverable | Exact path inside the archive | Status |
| --- | --- | --- |
| Overview / README | `README.md` | Included |
| Presentation | `Presentation/Team_EiGen_Presentation.pdf`, `.pptx` | Included; 14 slides |
| Source archive | `Source_Code_Reference/incident-agent-source.zip` | Included; excludes the outer submission ZIP and demo MP4 |
| Submission notes | `Documentation/README_SUBMISSION.md`, `Documentation/SUBMISSION_CHECKLIST.md`, `Documentation/SUBMISSION_FORM_ANSWERS.md` | Included |
| Demo | `Demo/Team_EiGen_Final_Demo.mp4` | Included; 2:40 genuine live demo (local qwen3.5:4b) |
| Demo review/caveats | `Documentation/FINAL_VIDEO_REVIEW.md` | Included |
| Sample incident inputs | `Sample_Incidents.zip` | Included |
| Generated packages | `Generated_Outputs/<scenario>/` | 13 scenarios included, all 18/18 |
| Approval packages and reasoning traces | `Approval_Packages/`, `Reasoning_Traces/` | Included |
| Design, usage, operations, schema docs | `Documentation/` | Included |

## Evaluation and limitations

All 13 scenarios were regenerated with the real local model and scored against `tests/expected/*.json`:

- Development scenarios: **180/180 checks**, root-cause/component **10/10**
- Held-out scenarios: **54/54 checks**, root-cause/component **3/3**
- All 13 packages: `approval_gate.decision = PENDING`; recommendations `PROPOSED_NOT_APPLIED` when present; none applied
- Wrong-high-confidence: 0

The independent scorer checks configured phrase presence and root-component labeling, **not** logical entailment or full causal correctness. Its 234/234 result must not be reported as causal-accuracy proof.

## Verification status

| Check | Result |
| --- | --- |
| PDF and PPTX slide count | 14 pages / 14 slides |
| All 13 scenario scorer checks | 180/180 dev, 54/54 held |
| Root-cause/component checks | 13/13 |
| Approval gates PENDING | 13/13 |
| Recommendations applied | 0 |
| Wrong-high-confidence packages | 0 |
| Fresh local-model runs | 13/13 (qwen3.5:4b) |
| Private judge Q&A document | Not included |
| Nested source archive | Does not include the outer ZIP or demo video |
| Full pytest suite | 422 passed, 2 skipped; 9 pre-existing Windows environment failures (symlink/path-traversal/deep JSON), unrelated to submission logic |
