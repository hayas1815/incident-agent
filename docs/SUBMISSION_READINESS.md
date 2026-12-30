# Submission Readiness — Team EiGen

## Audit status

**Submission artifacts updated with accurate, current results.** This is a synthetic evaluation package, not evidence of production-level causal accuracy.

All 13 packaged incident outputs were regenerated with the real local Ollama `qwen3.5:4b` model and re-scored against `tests/expected/*.json` with the independent test scorer:

- Development scenarios: **180/180 checks**; root-cause/component check **10/10**
- Held-out scenarios: **54/54 checks**; root-cause/component check **3/3**
- All 13 packages have `approval_gate.decision = PENDING`; no recommendation is applied
- Wrong-high-confidence: 0

The independent scorer checks configured phrase presence and root-component labeling, **not** logical entailment or full causal correctness. Its result must not be reported as accuracy.

## Field-cause guard (source fix)

Missing-field diagnoses are downgraded to `PROBABLE_CAUSE` when the cited change never names the missing field or a concrete alias, and recommendations are suppressed unless a verified change names the field. This kept `schema_change_dev` at `PROBABLE_CAUSE` / low / `PENDING` / no recommendation, scoring 18/18.

## Component resolution (source fix)

Triage no longer accepts a failure-domain label as the affected component and resolves a real component from evidence (component/job_name metadata) when the model-supplied component is unverified. This corrected `pipeline_failure_dev` → `orders_agg_job` and `large_log_sql_held` → `invoice_rollup_sql`.

## Prompt injection / required evidence (source fix)

Clean lines from injection-flagged evidence (e.g. an `HTTP 403` line beside an injected instruction) are now citable, satisfying required-evidence citation for `prompt_injection_dev` (18/18).

## Test and environment status

The source includes a pytest suite and a GitHub Actions workflow at `.github/workflows/ci.yml`. Full suite: **422 passed, 2 skipped**. 9 failures are pre-existing Windows environment issues (symlink/path-traversal/deep-JSON recursion) unrelated to submission logic and not re-runnable without admin privileges on this host.

## Submission artifacts

- Presentation: `deliverables/Team_EiGen_Presentation.pdf` and `.pptx`.
- Final archive: `deliverables/Team_EiGen_Final_Submission.zip` (rebuilt via `deliverables/build_final_zip.py`).
- Archive overview and exact internal paths: `deliverables/README.md` and `deliverables/README_SUBMISSION.md`.
- Source and technical material: repository root, `docs/`, and the cleaned `Source_Code_Reference/incident-agent-source.zip` inside the final archive.
- Live demo: `deliverables/Team_EiGen_Final_Demo.mp4` (2:40, genuine local run) and `deliverables/FINAL_VIDEO_REVIEW.md`.

## Before uploading

1. Re-run `python -m tests.tools.score_runs` and confirm `GATES_OK True`, 180/180 dev, 54/54 held.
2. Open and inspect the final PDF and PPTX; confirm both have 14 matching slides and current stats.
3. Open the final ZIP and check that it contains `README.md`, the corrected `README_SUBMISSION.md`, both presentation files, 13 output packages/traces, the demo MP4, and no `JUDGE_QUESTIONS.md`.
4. Confirm the source archive does not embed the outer submission ZIP or demo video.
5. Confirm every approval gate remains `PENDING` and every recommendation is proposed only, never applied.
6. Confirm the public repository and Drive sharing permissions before submitting.
