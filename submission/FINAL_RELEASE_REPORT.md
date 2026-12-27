# Final Release Report

## Release identity

- Commit: `f544e6b0090d391d31cf1986764fe21791e0e33d`
- Branch: `main`
- Repository: https://github.com/hayas1815/incident-agent
- Requested tag: `shaastra-2027-final` (tag creation pending at release freeze)

## Verification

- Full test suite: 427 passed in 52.20 s.
- Secret scan: PASS, 0 unallowed hits.
- Structural benchmark: 108/108, 0 failures.
- Real-model benchmark: 108/108 completed; 99/99 applicable causal classifications; 97/108 fully passed; mean check pass rate 0.9943; 0 errors.
- Ledger verification: 13/13 PENDING packages, every canonical ledger verified.
- Replay: schema and deterministic package match verified for `sql_error_dev`.
- Approval: sandbox approval hash chain and package binding verified.
- Git diff: clean; no whitespace errors.

## Deliverables

- Final demo: `deliverables/Team_EiGen_Final_Demo.mp4`
- Final structured ZIP: `deliverables/Team_EiGen_Final_Submission.zip`
- PDF presentation: `deliverables/Team_EiGen_Presentation.pdf`
- PPTX presentation: `deliverables/Team_EiGen_Presentation.pptx`
- Technical design PDF: `docs/Technical_Design_Document.pdf`
- Usage declaration: `docs/USAGE_DECLARATION.md`
- Compliance matrix: `submission/FINAL_DELIVERABLE_COMPLIANCE_MATRIX.md`
- Judge questions: `submission/JUDGE_QUESTIONS.md`

## ZIP

- Path: `deliverables/Team_EiGen_Final_Submission.zip`
- Size: 17,246,313 bytes
- SHA-256: `72c1ec1b64bc519f81e2832c1892846131007e12d10b33672b3fae644ea12409`
- ZIP test: passed
- Extracted in clean temporary directory: passed
- 13 generated output directories; 13 trace and reasoning files; 13 approval package copies.

## Video

- Path: `deliverables/Team_EiGen_Final_Demo.mp4`
- Size: 11,304,257 bytes
- SHA-256: `2d84d1e279b3318d864831a82dd75892b9212523a670523369e98a992119cc79`
- Duration: 314.296 s
- Resolution: 1920×1080, 30 fps H.264, AAC mono audio
- Frame contact-sheet review found no OpenCode or screen-capture content.

## Remaining limitations

- Replay guarantees recorded-response reproducibility, not live-model sampling determinism.
- No external penetration test or hosted CI run was performed.
- External portal-specific file-size and format restrictions could not be independently confirmed from repository-local official text.
- 108 benchmark and 427 test metrics use different scopes and must not be combined.