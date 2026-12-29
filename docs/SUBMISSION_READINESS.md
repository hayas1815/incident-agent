# Submission Readiness — Team EiGen

## Audit status

**Submission artifacts updated with limitations disclosed.** This is a synthetic evaluation package, not evidence of production-level causal accuracy.

The packaged 13 incident outputs were re-scored against `tests/expected/*.json` with the independent test scorer after tightening the schema-change check:

- Development scenarios: **178/180 checks**; root-cause/component check passes **8/10**.
- Held-out scenarios: **53/54 checks**; root-cause/component check passes **2/3** (only three held-out cases).
- All 13 packages have `approval_gate.decision = PENDING`; no recommendation is applied.
- **Manual review found three output errors:** `schema_change_dev` blames a retry-config change rather than the `customer_id` → `cust_id` rename; `large_log_sql_held` and `prompt_injection_dev` use incorrect component names.
- The source now downgrades missing-field diagnoses to `PROBABLE_CAUSE` when the cited change does not identify the field; a recommendation is suppressed. This safeguard passed a scripted end-to-end regression test.
- The archived 13 packages have **not** been regenerated with this safeguard: no local Ollama server is available in this environment. Those packages still contain the three disclosed errors; do not present them as fixed.
- The independent scorer checks configured phrase presence and root-component labeling, not logical entailment or full causal correctness. Its 8/10 + 2/3 result must not be reported as accuracy.
- No package is marked HIGH confidence (0/13), so “zero high-confidence errors” is not a meaningful calibration claim.

The previous `outputs/final_stats.json` contained 108-scenario benchmark statistics and was not valid input for the 13-package presentation. The current deck uses the packaged runs' own usage manifests and separately labels the 13-case scorer results.

## Test and environment status

The source includes a pytest suite and a GitHub Actions workflow at `.github/workflows/ci.yml`. The full suite was **not re-verified in this packaging environment**: this workspace has Python 3.10, while the project targets Python 3.11/3.12, and pytest collection stops on Windows because the approval module imports the Unix-only `fcntl` module. The focused scorer suite did pass (36 tests). Do not repeat historical full-suite test-count claims as a current run without executing the suite in the supported environment.

## Submission artifacts

- Presentation: `deliverables/Team_EiGen_Presentation.pdf` and `.pptx`.
- Final archive: `deliverables/Team_EiGen_Final_Submission.zip`.
- Archive overview and exact internal paths: `deliverables/README.md` and `deliverables/README_SUBMISSION.md`.
- Source and technical material: repository root, `docs/`, and the cleaned `Source_Code_Reference/incident-agent-source.zip` inside the final archive.

## Before uploading

1. Open and inspect the final PDF and PPTX; confirm both have 14 matching slides.
2. Open the final ZIP and check that it contains `README.md`, the corrected `README_SUBMISSION.md`, both presentation files, 13 output packages/traces, and no `JUDGE_QUESTIONS.md`.
3. Confirm the source archive does not embed the outer submission ZIP or demo video.
4. Keep the three known output defects disclosed; do not treat the keyword score as causal accuracy.
5. Confirm every approval gate remains `PENDING` and every recommendation is proposed only, never applied.
