# Final Judge Preparation

**Implementation evidence:** current source on the public `main` branch; see the current GitHub commit history.

## Project problem
The project reduces manual data-platform incident investigation by correlating a bundle’s alerts, logs, configuration, change history and past incidents into a traceable diagnosis package.

## Why this differs from monitoring
Monitoring detects signals. EiGen investigates competing causes through bounded read-only tools, verifies quoted evidence and returns uncertainty or a PENDING proposal rather than an inferred guaranteed fix.

## Autonomous investigation
Code chooses allowed tool classes and hypothesis structure. The model performs constrained judgments. The verifier checks evidence IDs, exact quote matches, span/order, corroboration and injection flags.

## Hallucination control
No model-chosen file paths or tool execution; claims require ledger evidence; confidence is deterministic; unsupported and weak evidence result in no confirmed root cause or no recommendation.

## Hash chain
Evidence entries contain content and entry hashes plus previous hashes. Approval records are bound to package bytes and chained by record hash.

## Replay guarantee
Replay guarantees that a versioned recorded-response envelope and manifest reproduce a deterministic package payload and that schema/digests match. It does not guarantee that a live provider will sample identically across machines.

## Level 1 and Level 2
Level 1 triages, investigates and diagnoses. Level 2 adds deterministic proposal details, risks, validation and rollback. No change is executed.

## Missing evidence
The system emits low confidence and a missing-evidence list. It does not fabricate a root cause.

## Unseen incidents
A small held-out set and structural benchmark are evidence of limited generalisation, not field accuracy. Novel layouts may be conservative or fail-closed.

## Failure behavior
Invalid model output is schema-validated and retried. Persistent failure falls back to a deterministic undetermined result. Replay remains usable with a recorded envelope.

## Prompt injection
Incident evidence is untrusted. Pattern-based masking and injection detection prevent directives from supporting conclusions. Detection is not perfect for novel formats.

## Infrastructure execution
The broker has no infrastructure-changing verb. Browser and CLI approval records are separate; proposed changes remain `PROPOSED_NOT_APPLIED`.

## Confidence
Confidence uses a deterministic rubric based on verified claims, change timing, ordering, corroboration and missing-evidence penalties. The model does not state the score.

## Biggest limitation
The 4B model, deterministic causal rubric and synthetic benchmark set do not establish production generalisation or formal causal proof.

## Difficult judge questions

**Why AI instead of rules?** Rules handle known patterns, while bounded model judgments help correlate new combinations. Every conclusion is then constrained by code, evidence and a verifier.

**What happens if two hypotheses fit?** Hypotheses are supported/refuted separately. If evidence cannot confirm one cause, the classification becomes probable/contributing/insufficient rather than confirmed.

**Can the system execute changes?** No. There are no infrastructure write tools or apply functions.

**What do the scores establish?** The packaged 13 cases score 178/180 development and 53/54 held-out checks (8/10 and 2/3 root-cause/component checks). These are phrase/component checks, not causal accuracy. Manual review found three output errors. The 99/99 result is from a separate historical 108-scenario benchmark; it does not describe these 13 packages. The new field-cause guard was not run against the archived outputs.

**What exactly does replay guarantee?** Recorded responses, package composition and manifest/digest matching. It is not a live-provider determinism claim.

**What happens if provider access fails?** A schema or provider failure fails closed or degrades to replay/undetermined behavior; no system change occurs.

## Three-minute explanation
See `THREE_MINUTE_PROJECT_PITCH.md`.

## Live demo checklist
See `LIVE_JUDGE_DEMO_RUNBOOK.md`.