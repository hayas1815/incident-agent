# Team EiGen — Incident Intelligence Agent

This archive contains the Level 1 + Level 2 hackathon submission for the SHAASTRA 2027 Self-Healing Platform challenge.

## Contents

- `Presentation/Team_EiGen_Presentation.pdf` and `.pptx` — 14-slide presentation
- `Source_Code_Reference/incident-agent-source.zip` — source archive, excluding the demo video and submission zip
- `Documentation/` — README, design and operations documents, usage declaration, and submission notes
- `Demo/Team_EiGen_Final_Demo.mp4` — narrated walkthrough
- `Documentation/FINAL_VIDEO_REVIEW.md` — duration, scope and historical-metric caveats
- `Sample_Incidents.zip` — synthetic incident inputs
- `Generated_Outputs/<scenario>/` — JSON/HTML packages, traces, manifests, usage reports, and integrity records
- `Approval_Packages/` and `Reasoning_Traces/` — reviewer-focused package and trace copies

## Safety

The agent is designed as a read-only investigator and recommendation system. Packages stop at `approval_gate.decision = PENDING`; recommendations are proposals only and are never applied automatically.

## Evaluation caveat

The stricter root-cause/component checks pass on 8 of 10 development and 2 of 3 held-out packages, but this does **not** establish causal accuracy. Manual review found a wrong root-cause answer in `schema_change_dev` (the actual issue is the `customer_id` → `cust_id` rename) and incorrect component labels in `large_log_sql_held` and `prompt_injection_dev`. A field-specific safeguard is now in source, but the archived outputs were not rerun and retain these errors because no local Ollama server is available. See `Documentation/README_SUBMISSION.md` for details.
