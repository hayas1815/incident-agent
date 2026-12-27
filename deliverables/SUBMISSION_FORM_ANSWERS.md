# Team EiGen — Unstop / Hackathon Registration & Submission Info

Copy-paste fields for the Unstop submission form (SHAASTRA 2027 · FedEx SMART Center Hackathon, Self-Healing Platform · Level 1 + Level 2).

## Team
- **Team name:** Team EiGen
- **Members:** Karthika I · Keerthanadevi Murugan · Deepan Ananda Kumar A · Hayagreevan K
- **Institute:** IIT Madras (team members as per Unstop registration)

## Project
- **Title:** Incident Intelligence Agent — Self-Healing Platform (Level 1 + Level 2)
- **GitHub repository (public):** https://github.com/hayas1815/incident-agent
- **Short description:**

  Incident Intelligence Agent takes one abnormal signal from a data platform and autonomously investigates it across logs, metadata, lineage, configuration, audit events, git history and past incidents using read-only tools. It decides whether the signal is a real incident or false alarm, classifies the failure domain and severity, evaluates competing hypotheses, and produces an evidence-grounded root-cause diagnosis with a computed confidence, missing-evidence list and a human-review approval package (JSON + plain HTML + reasoning trace + usage report). For real incidents with a verified root cause, deterministic code proposes a remediation with risks, impacted components, validation plan and rollback (`PROPOSED_NOT_APPLIED`). Code enforces read-only access, masks secrets before any model call, flags prompt-injection attempts, builds claims from verified verbatim evidence quotes, stops at the human approval gate (PENDING), and never applies a change; review decisions are recorded separately through CLI or local browser UI.

- **Tech stack / models:** Python 3.11, local Ollama `qwen3.5:4b` (temperature 0, fixed seed, pinned digest), pydantic, sqlglot, networkx, Jinja2, PyYAML, tzdata. No external services; egress disabled by default.
- **Level:** Level 1 + Level 2. The project implements detection, investigation, diagnosis, remediation recommendation, risks, validation, rollback, and a human approval gate. Recommendations are never applied.

## Links / files to submit
| Requirement | What to provide |
| --- | --- |
| Presentation (PPT/PDF) | Upload `docs/Team_EiGen_Presentation.pdf` (14 professionally designed slides — recommended for viewing) or the editable `.pptx`; covers all 12 FAQ Q66 sections in plain language for non-technical reviewers and shows implemented Level 1 + Level 2 |
| Source code | GitHub link: https://github.com/hayas1815/incident-agent (public) — archive also in `SOURCE_CODE.md` / `incident-agent-source.zip` |
| README | `docs/README.md` (also in repo root) |
| Demonstration video | Upload `demo/Team_EiGen_Final_Demo.mp4` (1920×1080 Pass 3 walkthrough: real package, replay, ledger integrity, uncertainty, injection, safety, recommendation and human review). Preserve `demo/Team_EiGen_Demo.mp4` as the earlier Round 2 asset. |
| Sample incident inputs | `sample_incidents.zip` (13 bundles, no expected answers) |
| Generated outputs | `generated_outputs/` (package.json, package.html, trace.json, usage.json, reasoning.md per scenario) |
| Technical design document (≤4 pages) | `docs/Technical_Design_Document.pdf` (3 pages) / `docs/DESIGN_DOC.md` |
| Usage declaration | `docs/USAGE_DECLARATION.md` (models, digest, tokens, tool calls, wall time, hardware, external services) |

Everything is packaged in `deliverables/Team_EiGen_Submission.zip` as a backup, and the expanded folder is `submission/`.

## Suggested form checklist
1. Make the Google Drive folder / files shared **Anyone with the link can view** if uploading links instead of files.
2. Verify repo visibility: https://github.com/hayas1815/incident-agent returns public.
3. Paste the GitHub link and upload the presentation + demo video + submission folder/zip.
4. Submit **before 11:50 PM IST on 29 Dec 2026** (hard deadline 11:59 PM).
