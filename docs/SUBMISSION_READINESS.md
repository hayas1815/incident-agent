# Submission Readiness — Team EiGen

## Status

**READY WITH VERIFIED PASS 3 UPDATES** (review official upload restrictions before submission)

> **Pass 3 hardening note (uncommitted working-tree changes):** The source now also
> implements explicit causal classification and remediation gating (`CONFIRMED_CAUSE`
> only), evidence provenance/hash chains, hash-chained approval records, deterministic
> replay manifests, browser CSRF/Origin/Host protections, Rule 3 structural ranking,
> bounded read-only SQLite intake, and an independent 108-scenario structural
> benchmark. Current local verification: `411 passed`, benchmark `--check`
> `108/108`, secret scan `PASS`, scenario checker all 13 without FAIL (one
> pre-existing spread WARN on `far_from_cause_dev`). The Round 2 scores/artifacts
> below and the 13 packages under `submission/generated_outputs/` predate these
> fields and were not regenerated. See `docs/FINAL_10_10_READINESS_REPORT.md` for
> the honest weighted status and regeneration steps.

The project implements the complete Level 1 + Level 2 scope:

- Detection and false-alarm handling
- Evidence-grounded root-cause diagnosis
- Deterministic claim verification
- Remediation recommendations
- Risks and impacted components
- Validation plans
- Rollback steps
- Human approval gate
- CLI and browser review interface
- Live demonstration
- No recommendation is applied automatically

## Verified final scores

- Tests: **374/374 passing**
- Dev scoring: **150/150**
- Held-out scoring: **45/45**
- Root-cause score: **10/10 dev + 3/3 held-out**
- High-confidence wrong answers: **0**
- Recommendation packages: **11/11 applicable real incidents**
- False alarm recommendations: **0**
- Weak-evidence recommendations: **0**
- Package gates: **13/13 PENDING**
- Secret scan: **PASS**

## Submission files

| Deliverable | Location |
|---|---|
| Presentation PDF | `deliverables/Team_EiGen_Presentation.pdf` |
| Presentation PPTX | `deliverables/Team_EiGen_Presentation.pptx` |
| Primary Pass 3 demo video | `deliverables/Team_EiGen_Final_Demo.mp4` |
| Preserved Round 2 demo | `deliverables/Team_EiGen_Demo.mp4` |
| Final submission zip | `deliverables/Team_EiGen_Final_Submission.zip` |
| Submission zip | `deliverables/Team_EiGen_Submission.zip` |
| Expanded submission folder | `submission/` |
| Generated outputs | `submission/generated_outputs/<scenario>/` |
| Technical design | `docs/Technical_Design_Document.pdf` |
| Usage declaration | `docs/USAGE_DECLARATION.md` |
| Teammate guide | `docs/TEAMMATE_GUIDE.md` |
| Level 2 design | `docs/LEVEL2_DESIGN.md` |
| Package schema | `docs/package.schema.json` |
| Bundle format | `docs/BUNDLE_FORMAT.md` |

## Submission upload steps

1. Upload the PDF presentation and PPTX backup.
2. Upload `Team_EiGen_Final_Demo.mp4` as the primary Pass 3 demonstration; the older Round 2 video remains preserved for reference.
3. Paste the public GitHub repository link.
4. Upload `Team_EiGen_Submission.zip` or provide the Drive folder link.
5. Share all files as **Anyone with the link → Viewer**.
6. Submit before the Round 2 deadline (29 Dec 2026, 11:59 PM IST).

## What to demonstrate live

1. Run one incident from `outputs/incidents/`.
2. Show evidence masking and read-only tooling.
3. Show triage and dependency investigation.
4. Show the verified root cause and claim evidence.
5. Show the proposed remediation with risks.
6. Show validation and rollback considerations.
7. Show `PROPOSED_NOT_APPLIED` and `PENDING`.
8. Record approve/reject/request-more-investigation through CLI or browser UI.
9. Confirm no system change occurred.
10. Show a false alarm or weak-evidence case with no unsafe recommendation.
