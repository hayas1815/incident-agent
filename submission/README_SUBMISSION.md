# Team EiGen — Level 1 + Level 2 Submission

**Project:** Incident Intelligence Agent — Self-Healing Platform (SHAASTRA 2027 · IITM FedEx SMART Center Hackathon)  
**Team:** Karthika I · Keerthanadevi Murugan · Deepan Ananda Kumar A · Hayagreevan K  
**Repository:** https://github.com/hayas1815/incident-agent

| Deliverable | Location |
| --- | --- |
| Presentation (PDF + PPTX) | `docs/Team_EiGen_Presentation.pdf`, `docs/Team_EiGen_Presentation.pptx` |
| Source code (public GitHub + archive) | `SOURCE_CODE.md`, `incident-agent-source.zip` |
| README | `docs/README.md` |
| Demonstration videos | `demo/Team_EiGen_Final_Demo.mp4` (primary Pass 3); `demo/Team_EiGen_Demo.mp4` (preserved Round 2) |
| Sample incident inputs (13 bundles, no expected answers) | `sample_incidents.zip` |
| Generated outputs (JSON, HTML, trace, usage, reasoning) | `generated_outputs/<scenario>/` |
| Technical design document (3 pages) | `docs/Technical_Design_Document.pdf`, `docs/DESIGN_DOC.md` |
| Level 2 design (recommendation + approval gate) | `docs/LEVEL2_DESIGN.md` |
| Usage declaration | `docs/USAGE_DECLARATION.md` |
| Output schema & bundle format | `docs/OUTPUT_SCHEMA.md`, `docs/package.schema.json`, `docs/BUNDLE_FORMAT.md` |
| Teammate guide & readiness checklist | `docs/TEAMMATE_GUIDE.md`, `docs/SUBMISSION_READINESS.md` |

Every package ends at the human approval gate (`approval_gate.decision = "PENDING"`).
Real incidents with a verified root cause include a deterministic recommendation with
`status = "PROPOSED_NOT_APPLIED"`, risks, impacted components, validation plan and rollback.
False alarms and weak or unverified evidence keep `recommendation = null`.
The agent is read-only; no change is ever applied. Human review decisions are stored separately
in `approval.json` and never mutate the package or any investigated system.
