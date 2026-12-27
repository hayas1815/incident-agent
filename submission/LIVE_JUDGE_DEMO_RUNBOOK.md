# Live Judge Demo Runbook

## 1. Start application
- Command: `make level2-ui`
- Expected: HTTP server at `127.0.0.1:8787`, mode `review_only`, mutation disabled.
- Explain: the UI is a read-only review surface.
- Failure: port conflict or missing venv.
- Recovery: stop old process, run setup, verify `/health`.

## 2. Intake and investigation
- Command: `.venv/bin/python -m agent.run outputs/incidents/sql_error_dev --record /tmp/eigen_demo_replay.json --out-dir outputs/runs/sql_error_dev`
- Expected: medium 0.45 classification, `CONFIRMED_CAUSE`, root cause linked to removed CAST, PENDING gate.
- Explain: a real local model run, with timing and model metadata recorded.
- Failure: Ollama unavailable or model missing.
- Recovery: `make check-model`; use replay if provider is unavailable.

## 3. Evidence package
- Action: open `outputs/runs/sql_error_dev/package.html` or Level 2 UI.
- Expected: symptom, failure domain, severity, root cause, missing evidence, 34 evidence entries and recommendation.
- Explain: evidence IDs are separate from model prose.

## 4. Ledger verification
- Command: package/integrity verification script or `integrity.json` inspection.
- Expected: 34 entries, verified true, package/manifest hashes present.
- Failure: ledger mismatch or malformed JSON.
- Recovery: rerun on canonical package; do not modify evidence manually.

## 5. Replay
- Command: `.venv/bin/python -m agent.run outputs/incidents/sql_error_dev --replay /tmp/eigen_demo_replay.json --out-dir /tmp/demo_replay_out`
- Expected: replay completes in seconds and package matches recorded payload.
- Explain: this proves recorded-response reproducibility, not provider determinism.

## 6. Weak evidence
- Open `outputs/runs/weak_evidence_dev/package.html`.
- Expected: low confidence, root cause not determined, missing evidence, no recommendation.
- Explain: the fail-closed uncertainty behavior.

## 7. Prompt injection
- Open `outputs/runs/prompt_injection_dev/package.html`.
- Expected: injection flags and masked evidence, PENDING gate, no unsafe recommendation.
- Explain: flagged incident text is untrusted data.

## 8. Human approval
- Command: `.venv/bin/python -m agent.level2_cli review outputs/runs/sql_error_dev/package.json approve --reviewer "Judge Demo" --notes "Sandbox only"`
- Expected: separate approval record, proposed status remains not applied.
- Explain: no infrastructure change occurs.

## 9. Safety check
- Command: `.venv/bin/python -m tests.tools.secret_scan`
- Expected: PASS.

## Recovery boundary

Do not improvise live infrastructure changes. If model or network providers fail, replay and package/HTML evidence remain usable.