# Three-Minute EiGen Project Pitch

## Problem

Monitoring tells an engineer that a data-platform signal is failing, but it does not reliably explain why. Manual investigation requires correlating logs, lineage, configuration, change history and past incidents.

## Solution

EiGen is a read-only incident intelligence agent. It ingests a bounded incident bundle, investigates competing hypotheses, grounds claims in a SHA-256 evidence ledger and produces a clear diagnosis package.

## Innovation

The system separates three things that are often conflated: symptom, cause and remediation. Code controls tools and claim assembly. The model suggests bounded judgments. A deterministic verifier checks verbatim evidence, ordering and corroboration before a cause classification is emitted.

## Architecture

A ReadOnlyBroker gathers files, repository history and SELECT-only SQL. A deterministic graph and timeline connect evidence. The verifier produces grounded claims and a confidence rubric. JSON and HTML packages expose trace, usage, missing evidence and Level 2 recommendation details.

## Safety

Secrets and PII are masked. Prompt-injection text is quarantined as untrusted data. All evidence and approval artifacts use hash chains. SQL and file access are read-only. The browser and CLI expose review decisions only. No proposed infrastructure change is ever applied automatically.

## Measured results

The packaged 13 scenarios score 178/180 development checks and 53/54 held-out checks, but these phrase/component checks are not causal accuracy. Manual review found three errors in the packaged outputs. A field-specific guard is now in the source and requires a missing field to be linked to cited change evidence before confirmation; the archived outputs were not regenerated with it because no local model endpoint was available. The 108-scenario benchmark and historical 427-test report are separate, dated results.

## Differentiation

EiGen does not claim that every model answer is correct. Instead it reports low confidence or missing evidence, preserves traceability and stops at PENDING human approval. That makes uncertainty and control visible rather than hiding them behind a confident narrative.

## Close

The result is not an autonomous change system. It is an evidence-grounded, auditable incident investigator that helps an engineer decide what to do safely.