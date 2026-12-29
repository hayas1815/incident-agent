# Team EiGen — Submission Form Answers

## Team

- **Team name:** Team EiGen
- **Members:** Karthika I · Keerthanadevi Murugan · Deepan Ananda Kumar A · Hayagreevan K
- **Institute:** IIT Madras (per team registration)

## Project

- **Title:** Incident Intelligence Agent — Self-Healing Platform (Level 1 + Level 2)
- **Repository:** https://github.com/hayas1815/incident-agent
- **Description:** A read-only, evidence-grounded agent that investigates data-platform incidents, records cited evidence and uncertainty, and proposes—but never applies—remediation behind a human `PENDING` approval gate. It masks secrets and flags prompt-injection attempts.
- **Stack/model:** Python 3.11+, Ollama `qwen3.5:4b` for the recorded local runs, Pydantic, SQLGlot, NetworkX, Jinja2, PyYAML, tzdata. Packaged runs declare no external services.

## Uploads

- **PDF/PPTX:** `docs/Team_EiGen_Presentation.pdf` / `.pptx` (14 slides)
- **Demo:** `demo/Team_EiGen_Final_Demo.mp4` (1920×1080, H.264, 30 fps, 5:14)
- **Expanded package:** this `submission/` folder
- **Downloadable ZIP:** `deliverables/Team_EiGen_Final_Submission.zip`; see `deliverables/README_SUBMISSION.md` for exact internal paths
- **Design/usage docs:** `docs/Technical_Design_Document.pdf`, `docs/USAGE_DECLARATION.md`

## Evaluation disclosure

The archived model outputs have not been rerun after a field-specific safeguard was added to source. Manual review found a wrong cause in `schema_change_dev` and wrong component labels in `large_log_sql_held` and `prompt_injection_dev`. The package scorer returns 178/180 development checks and 53/54 held-out checks (8/10 and 2/3 root-cause/component checks); this is not causal-accuracy evidence. The demo is a narrated artifact walkthrough, not a freshly recorded live end-to-end run. Full pytest was not verified in this Windows/Python 3.10 environment.
