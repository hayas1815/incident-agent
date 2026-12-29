# Submission Artifact Audit — Team EiGen

**Repository:** https://github.com/hayas1815/incident-agent  
**Audit date:** 2026-12-29

## Artifact inventory

| Item | Current location | Verified status |
| --- | --- | --- |
| Expanded outputs | `submission/generated_outputs/<scenario>/` | 13 package/trace/usage sets present |
| Downloadable archive | `deliverables/Team_EiGen_Final_Submission.zip` | ZIP CRC/path check passed; contains 13 output packages and 13 PENDING gates |
| Presentation | `deliverables/Team_EiGen_Presentation.pdf`, `.pptx` | 14 pages / 14 slides; updated deck exists in repo, archive must be rebuilt to contain latest revision |
| Demo | `deliverables/Team_EiGen_Final_Demo.mp4` | H.264 1920×1080, 30 fps; AAC mono; 5:14; narrated artifact walkthrough, not a live run |
| Technical/usage docs | `docs/`, `submission/docs/` | Present; legacy copies in `submission/` were being reconciled during this audit |
| Source | public GitHub plus archive inside the submission ZIP | Current field guard is in source; packages are not regenerated |

## Output evaluation

The 13 packaged outputs score **178/180 development checks** and **53/54 held-out checks**; root-cause/component checks pass **8/10** and **2/3**. These are phrase/component checks, not causal accuracy. Manual review found three errors in the packaged outputs: `schema_change_dev` asserts an unrelated retry-config cause, `large_log_sql_held` has the wrong root component label, and `prompt_injection_dev` has the wrong root component label.

The source now downgrades field-specific failures to `PROBABLE_CAUSE` and suppresses remediation when the cited change evidence does not link to the missing field. A scripted integration regression passes, but the 13 packaged outputs **predate that safeguard**. The local Ollama endpoint was unavailable, so no fresh-model run was performed; the existing schema package still includes the old false confirmation/recommendation.

## Verification limits

- Focused tests: **50 passed** across field guard, scorer, no-hardcoding, and diagnosis tests.
- Full pytest suite: not verified here; Python 3.10/Windows collection is blocked by the Unix-only `fcntl` import. Project target: Python 3.11/3.12.
- The demo is 5:14, uses synthetic narration and mostly cards/package screenshots. No official duration limit was independently checked; if the limit is three minutes, this file is too long.
- The video’s verification card contains historical `427` and `99/99` figures. It was not regenerated after the new guard and must not be treated as a current evaluation of the 13 shipped outputs.

**Status:** Core files are present and the ZIP is structurally valid, but the submission should not be described as “perfect” or fully current until the outputs and demo are regenerated and reviewed on a supported model environment.
