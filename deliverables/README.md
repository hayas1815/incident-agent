# Team EiGen — Incident Intelligence Agent

This archive contains the Level 1 + Level 2 hackathon submission for the SHAASTRA 2027 Self-Healing Platform challenge.

## Contents

- `Presentation/Team_EiGen_Presentation.pdf` and `.pptx` — 14-slide presentation
- `Source_Code_Reference/incident-agent-source.zip` — source archive (excludes the demo video and submission zip)
- `Documentation/` — README, design and operations documents, usage declaration, and submission notes
- `Demo/Team_EiGen_Final_Demo.mp4` — narrated live demo (2:40, genuine local-model run)
- `Documentation/FINAL_VIDEO_REVIEW.md` — duration, scope, and scoring basis
- `Sample_Incidents.zip` — synthetic incident inputs
- `Generated_Outputs/<scenario>/` — JSON/HTML packages, traces, manifests, usage reports, and integrity records for 13 fresh scenarios
- `Approval_Packages/` and `Reasoning_Traces/` — reviewer-focused package and trace copies

## Safety

The agent is designed as a read-only investigator and recommendation system. Packages stop at `approval_gate.decision = PENDING`; recommendations are proposals only and are never applied automatically.

## Evaluation results

All 13 scenarios were regenerated with the real local Ollama `qwen3.5:4b` model and scored against `tests/expected/*.json`:

- dev checks: 180/180; held-out checks: 54/54
- root-cause/component checks: 13/13
- all 13 gates: `PENDING`; wrong-high-confidence: 0

These are phrase/component checks against expected-answer files — **not** a measure of full causal accuracy.

## Known limitations

- The scorer checks configured phrase presence and root-component labeling, not logical entailment or full causal correctness.
- The all-scenario check totals must not be presented as proof of correct diagnoses.
