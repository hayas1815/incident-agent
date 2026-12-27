# Unseen Incident Evaluation

This evaluation uses the five challenge categories specified for a judge-facing design review. No official benchmark files or generator ground truth were modified.

## 1. Familiar incident with changed values

**Status:** structurally supported by generated scenarios and generic playbooks, but no separate new fixture was added to prove it.
**Judge conclusion:** unchanged evidence structure and values should follow normal intake/verifier paths. Correctness still depends on evidence order and verbatim quotes.

## 2. Incomplete evidence

**Real implementation behavior:** low confidence and `missing_evidence` are emitted rather than inventing a root cause.
**Demonstrated package:** `weak_evidence_dev` has low confidence 0.15 and no recommendation.

## 3. Contradictory evidence

**Real implementation behavior:** hypotheses can be supported and refuted separately; claims lacking confirmation are downgraded by the causal rubric.
**Not independently run:** no additional isolated contradictory fixture was created in this session.

## 4. Misleading symptom

**Real implementation behavior:** first affected component and symptom are separated from root-cause claims; change and outcome evidence must be consistent.
**Limitation:** symptom-level similarity may still bias ranking on novel layouts.

## 5. Insufficient evidence for a confident root cause

**Demonstrated package:** `weak_evidence_dev` says `root_cause` not determined, low 0.15, and `recommendation: null`.

## Conclusion

The system has explicit safe behavior for weak evidence and failed/contradictory hypotheses, but no new isolated five-scenario model run was added. The prior `INSUFFICIENT_EVIDENCE` package is real evidence of fail-closed behavior. Generalisation remains limited by the small held-out set and structural 4B-model rubric.