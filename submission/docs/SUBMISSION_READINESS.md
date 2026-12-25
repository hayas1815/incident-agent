# Round 2 Submission Readiness — Team EiGen

## Status

**READY FOR ROUND 2 FINAL SUBMISSION**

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

- Tests: **361/361 passing**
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
| Demo video | `deliverables/Team_EiGen_Demo.mp4` |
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
2. Upload the demo video.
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
