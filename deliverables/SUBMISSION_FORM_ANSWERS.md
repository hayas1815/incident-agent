# Team EiGen — Unstop / Hackathon Submission Info

Copy-paste fields for the Unstop submission form (SHAASTRA 2027 · IITM FedEx SMART Center Hackathon · Self-Healing Platform · Level 1 + Level 2).

## Team

- **Team name:** Team EiGen
- **Members:** Karthika I · Keerthanadevi Murugan · Deepan Ananda Kumar A · Hayagreevan K
- **Institute:** IIT Madras (team members as per Unstop registration)

## Project

- **Title:** Incident Intelligence Agent — Self-Healing Platform (Level 1 + Level 2)
- **Public GitHub repository:** https://github.com/hayas1815/incident-agent
- **Description:** Incident Intelligence Agent investigates an abnormal data-platform signal across logs, metadata, lineage, configuration, audit events, git history, and past incidents using read-only tools. It distinguishes real incidents from false alarms, classifies failure domain and severity, evaluates hypotheses, and creates an evidence-linked diagnosis with confidence and missing evidence. For verified causes, deterministic code proposes a remediation with risks, impact, validation, and rollback (`PROPOSED_NOT_APPLIED`). The workflow masks secrets, flags prompt-injection attempts, and stops at a human approval gate (`PENDING`); it never applies changes.
- **Stack/model:** Python 3.12, local Ollama `qwen3.5:4b` (temperature 0, fixed seed, timeout 300s), Pydantic, SQLGlot, NetworkX, Jinja2, PyYAML, tzdata. Packaged runs declare no external services.
- **Level:** Level 1 + Level 2; recommendations are proposals only.

## Files inside `Team_EiGen_Final_Submission.zip`

| Requirement | Exact path in the archive |
| --- | --- |
| Overview / README | `README.md` |
| Presentation (PDF + PPTX) | `Presentation/Team_EiGen_Presentation.pdf`, `Presentation/Team_EiGen_Presentation.pptx` |
| Source code | Public GitHub link; `Source_Code_Reference/incident-agent-source.zip` |
| Demo video | `Demo/Team_EiGen_Final_Demo.mp4` |
| Sample incident inputs | `Sample_Incidents.zip` |
| Generated outputs for 13 scenarios | `Generated_Outputs/<scenario>/` |
| Approval packages | `Approval_Packages/` |
| Reasoning traces | `Reasoning_Traces/` |
| Design docs, usage declaration, submission notes | `Documentation/` |

The package does not contain an expanded `submission/` folder. Its actual top-level folders are listed in `README.md`.

## Evaluation results (fresh runs)

All 13 scenarios were regenerated with the real local Ollama `qwen3.5:4b` model and scored against `tests/expected/*.json`:

- dev checks: 180/180; held-out checks: 54/54
- root-cause/component checks: 13/13
- all 13 gates: `PENDING`; wrong-high-confidence: 0

These are phrase/component checks against expected-answer files — **not** a measure of full causal accuracy.

Before uploading, verify repository visibility, Drive sharing permissions, the final PDF/PPTX, and the archive contents.
