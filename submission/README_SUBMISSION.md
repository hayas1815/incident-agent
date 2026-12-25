# Team EiGen — Level 1 + Level 2 Submission

**Project:** Incident Intelligence Agent — Self-Healing Platform (SHAASTRA 2027 · IITM FedEx SMART Center Hackathon)  
**Team:** Karthika I · Keerthanadevi Murugan · Deepan Ananda Kumar A · Hayagreevan K  
**Repository:** https://github.com/hayas1815/incident-agent

| Deliverable | Location |
| --- | --- |
| Presentation (PPTX) | `docs/Team_EiGen_Presentation.pptx` |
| Source code (public GitHub + archive) | `SOURCE_CODE.md`, `incident-agent-source.zip` |
| README | `docs/README.md` |
| Demonstration video | `demo/Team_EiGen_Demo.mp4` |
| Sample incident inputs (13 bundles, no expected answers) | `sample_incidents.zip` |
| Generated outputs (JSON, HTML, trace, usage, reasoning) | `generated_outputs/<scenario>/` |
| Technical design document (3 pages) | `docs/Technical_Design_Document.pdf`, `docs/DESIGN_DOC.md` |
| Usage declaration | `docs/USAGE_DECLARATION.md` |
- **Teammate guide:** `docs/TEAMMATE_GUIDE.md`
- **Level 2 design:** `docs/LEVEL2_DESIGN.md`

All packages end at the human approval gate (`approval_gate.decision = "PENDING"`). Verified real incidents also contain a `PROPOSED_NOT_APPLIED` recommendation with risks, validation, and rollback; false alarms and weak evidence have `recommendation = null`. No change is ever applied.
