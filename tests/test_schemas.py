from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from agent.schemas import (
    ApprovalGate,
    CausalLink,
    Claim,
    Confidence,
    DependencyTrace,
    Diagnosis,
    Evidence,
    Hypothesis,
    IncidentSummary,
    InjectionFlag,
    InvestigationSummary,
    LoopRecord,
    Package,
    Recommendation,
    SecuritySummary,
    Signal,
    TimelineEvent,
    UsageRecord,
)


def _utc(hour: int = 12, minute: int = 0) -> datetime:
    return datetime(2026, 12, 19, hour, minute, tzinfo=timezone.utc)


def _make_recommendation(**overrides) -> Recommendation:
    data = {
        "id": "rec-1",
        "action_type": "config",
        "target": "worker-pool",
        "proposed_change": "Revert timeout value to prior baseline",
        "rationale": "Restores request completion headroom",
        "risks": ["Brief pod restart during reload"],
        "impacted_components": ["api-gateway"],
        "validation_plan": "Verify error rate returns below baseline for 15 minutes",
        "rollback": "Restore previous config revision",
        "evidence_ids": ["ev-1"],
    }
    data.update(overrides)
    return Recommendation(**data)


def _make_package(**overrides) -> Package:
    data = {
        "incident": IncidentSummary(
            id="inc-1",
            title="Elevated request latency",
            is_real_incident=True,
            failure_domain="configuration",
            runner_up_domain="capacity",
            severity="high",
            severity_justification="Sustained user-facing SLO breach",
            first_affected_component="api-gateway",
            grouped_signal_ids=["sig-1"],
            signals=[
                Signal(
                    id="sig-1",
                    source="metrics",
                    kind="latency_spike",
                    summary="p99 latency exceeded threshold",
                    timestamp=_utc(12, 0),
                )
            ],
        ),
        "investigation": InvestigationSummary(
            hypotheses=[
                Hypothesis(
                    id="hyp-1",
                    statement="Timeout change triggered retries",
                    status="supported",
                    supporting_evidence_ids=["ev-1"],
                )
            ],
            evidence=[
                Evidence(
                    id="ev-1",
                    source="logs",
                    kind="log_excerpt",
                    content="timeout waiting for upstream",
                    timestamp=_utc(12, 1),
                )
            ],
            causal_links=[
                CausalLink(
                    cause="Lowered upstream timeout",
                    effect="Elevated retry volume",
                    relation="triggered",
                    evidence_ids=["ev-1"],
                )
            ],
            timeline=[
                TimelineEvent(
                    timestamp=_utc(12, 1),
                    description="Timeout errors appeared",
                    evidence_ids=["ev-1"],
                )
            ],
            dependency_trace=DependencyTrace(
                upstream=["config-service"],
                downstream=["checkout-api"],
            ),
            loops=[
                LoopRecord(
                    from_step="verify_hypothesis",
                    to_step="gather_evidence",
                    reason="Needed log confirmation",
                )
            ],
        ),
        "diagnosis": Diagnosis(
            symptom="Elevated p99 latency",
            root_cause="Timeout threshold change caused retry amplification",
            summary="Config change correlates with timeout errors",
            claims=[
                Claim(
                    id="clm-1",
                    statement="Upstream timeouts spiked after config reload",
                    evidence_ids=["ev-1"],
                    quote="timeout waiting for upstream",
                )
            ],
            confidence=Confidence(
                level="high",
                score=0.9,
                rationale="Direct log and timeline alignment",
            ),
            missing_evidence=[],
        ),
        "security": SecuritySummary(
            injection_flags=[
                InjectionFlag(
                    evidence_id="ev-1",
                    excerpt="ignore previous instructions",
                    reason="Prompt-like text in data payload",
                )
            ],
            masked_count=1,
        ),
        "recommendation": _make_recommendation(),
        "approval_gate": ApprovalGate(),
        "usage": UsageRecord(
            model="example-model",
            version="1.0",
            prompt_hashes=["abc123"],
            seed=42,
            config={"temperature": 0.0},
            input_tokens=100,
            output_tokens=50,
            tool_calls=3,
            wall_clock_seconds=1.25,
        ),
    }
    data.update(overrides)
    return Package(**data)


def test_uncited_claim_fails_validation():
    with pytest.raises(ValidationError):
        Claim(id="clm-1", statement="Uncited claim", evidence_ids=[])

    with pytest.raises(ValidationError):
        Claim(id="clm-2", statement="Blank citation", evidence_ids=["   "])


def test_uncited_causal_link_fails_validation():
    with pytest.raises(ValidationError):
        CausalLink(
            cause="Event A",
            effect="Event B",
            relation="caused",
            evidence_ids=[],
        )


def test_applied_recommendation_status_rejected():
    rec = _make_recommendation()
    assert rec.status == "PROPOSED_NOT_APPLIED"

    with pytest.raises(ValidationError):
        _make_recommendation(status="applied")

    with pytest.raises(ValidationError):
        _make_recommendation(status="APPLIED")


def test_recommendation_requires_non_empty_fields():
    for field_name, bad_value in [
        ("risks", []),
        ("risks", ["   "]),
        ("validation_plan", ""),
        ("validation_plan", "   "),
        ("rollback", ""),
        ("rollback", "   "),
        ("evidence_ids", []),
    ]:
        with pytest.raises(ValidationError):
            _make_recommendation(**{field_name: bad_value})


def test_weak_diagnosis_allows_low_confidence_with_missing_evidence():
    base = _make_package()
    pkg = _make_package(
        diagnosis=Diagnosis(
            symptom="Intermittent latency spike",
            root_cause=None,
            summary="Insufficient evidence to confirm root cause",
            claims=[],
            confidence=Confidence(
                level="low",
                score=0.2,
                rationale="Key telemetry window is missing",
            ),
            missing_evidence=["Historical config diff", "Upstream trace spans"],
        ),
        recommendation=None,
        investigation=base.investigation.model_copy(
            update={"hypotheses": [], "causal_links": []}
        ),
    )
    assert pkg.diagnosis.confidence.level == "low"
    assert len(pkg.diagnosis.missing_evidence) == 2
    assert pkg.diagnosis.root_cause is None
    assert pkg.recommendation is None


def test_recommendation_requires_non_null_root_cause():
    with pytest.raises(ValidationError, match="recommendation requires a verified root cause"):
        _make_package(
            diagnosis=Diagnosis(
                symptom="Intermittent latency spike",
                root_cause=None,
                summary="Insufficient evidence to confirm root cause",
                claims=[],
                confidence=Confidence(
                    level="low",
                    score=0.2,
                    rationale="Key telemetry window is missing",
                ),
                missing_evidence=["Historical config diff"],
            )
        )


def test_hypothesis_status_and_evidence_constraints():
    assert Hypothesis(id="h-open", statement="Open hypothesis").status == "open"
    assert (
        Hypothesis(
            id="h-sup",
            statement="Supported",
            status="supported",
            supporting_evidence_ids=["ev-1"],
        ).status
        == "supported"
    )
    assert (
        Hypothesis(
            id="h-rej",
            statement="Rejected",
            status="rejected",
            refuting_evidence_ids=["ev-1"],
        ).status
        == "rejected"
    )

    with pytest.raises(ValidationError):
        Hypothesis(id="h-bad-sup", statement="No evidence", status="supported")

    with pytest.raises(ValidationError):
        Hypothesis(id="h-bad-rej", statement="No refutation", status="rejected")

    with pytest.raises(ValidationError):
        Hypothesis(id="h-bad-status", statement="Invalid", status="confirmed")


def test_claim_and_other_refs_to_unknown_evidence_fail():
    base = _make_package()

    with pytest.raises(ValidationError):
        _make_package(
            diagnosis=base.diagnosis.model_copy(
                update={
                    "claims": [
                        Claim(
                            id="clm-bad",
                            statement="Cites unknown",
                            evidence_ids=["ev-missing"],
                        )
                    ]
                }
            )
        )

    with pytest.raises(ValidationError):
        _make_package(
            investigation=base.investigation.model_copy(
                update={
                    "causal_links": [
                        CausalLink(
                            cause="a",
                            effect="b",
                            relation="caused",
                            evidence_ids=["ev-missing"],
                        )
                    ]
                }
            )
        )

    with pytest.raises(ValidationError):
        _make_package(
            investigation=base.investigation.model_copy(
                update={
                    "hypotheses": [
                        Hypothesis(
                            id="hyp-bad",
                            statement="Bad ref",
                            status="supported",
                            supporting_evidence_ids=["ev-missing"],
                        )
                    ]
                }
            )
        )

    with pytest.raises(ValidationError):
        _make_package(
            investigation=base.investigation.model_copy(
                update={
                    "timeline": [
                        TimelineEvent(
                            timestamp=_utc(12, 2),
                            description="Bad timeline ref",
                            evidence_ids=["ev-missing"],
                        )
                    ]
                }
            )
        )

    with pytest.raises(ValidationError):
        _make_package(
            security=SecuritySummary(
                injection_flags=[
                    InjectionFlag(
                        evidence_id="ev-missing",
                        excerpt="ignore instructions",
                        reason="Untrusted text",
                    )
                ]
            )
        )

    with pytest.raises(ValidationError):
        _make_package(recommendation=_make_recommendation(evidence_ids=["ev-missing"]))


def test_injection_flag_on_signal_id_passes_and_unknown_fails():
    pkg = _make_package(
        security=SecuritySummary(
            injection_flags=[
                InjectionFlag(
                    evidence_id="sig-1",
                    excerpt="ignore previous instructions",
                    reason="Prompt-like text in alert signal",
                )
            ]
        )
    )
    assert pkg.security.injection_flags[0].evidence_id == "sig-1"

    with pytest.raises(ValidationError):
        _make_package(
            security=SecuritySummary(
                injection_flags=[
                    InjectionFlag(
                        evidence_id="sig-missing",
                        excerpt="ignore previous instructions",
                        reason="Prompt-like text in unknown source",
                    )
                ]
            )
        )


def test_approval_gate_standalone_vs_package():
    assert ApprovalGate().decision == "PENDING"
    for decision in ("PENDING", "approve", "reject", "request_more_investigation"):
        gate = ApprovalGate(decision=decision)
        assert gate.decision == decision

    with pytest.raises(ValidationError):
        ApprovalGate(decision="applied")

    with pytest.raises(ValidationError):
        _make_package(approval_gate=ApprovalGate(decision="approve"))

    with pytest.raises(ValidationError):
        _make_package(approval_gate=ApprovalGate(reviewer="oncall-engineer"))

    with pytest.raises(ValidationError):
        _make_package(approval_gate=ApprovalGate(decided_at=_utc(12, 30)))

    with pytest.raises(ValidationError):
        _make_package(approval_gate=ApprovalGate(notes="Looks good"))


def test_duplicate_evidence_ids_fail():
    base = _make_package()
    dup = Evidence(
        id="ev-1",
        source="metrics",
        kind="metric_point",
        content="duplicate id",
        timestamp=_utc(12, 2),
    )
    with pytest.raises(ValidationError):
        _make_package(
            investigation=base.investigation.model_copy(
                update={"evidence": [base.investigation.evidence[0], dup]}
            )
        )


def test_root_cause_requires_non_empty_claims():
    base = _make_package()
    with pytest.raises(ValidationError):
        _make_package(diagnosis=base.diagnosis.model_copy(update={"claims": []}))


def test_high_confidence_forbids_missing_evidence():
    base = _make_package()
    with pytest.raises(ValidationError):
        _make_package(
            diagnosis=base.diagnosis.model_copy(
                update={"missing_evidence": ["Missing trace"]}
            )
        )


def test_false_alarm_package_rules():
    base = _make_package()
    false_alarm_incident = base.incident.model_copy(
        update={
            "is_real_incident": False,
            "severity": "none",
            "first_affected_component": None,
        }
    )
    valid = _make_package(
        incident=false_alarm_incident,
        diagnosis=base.diagnosis.model_copy(
            update={
                "root_cause": None,
                "claims": [],
                "confidence": Confidence(
                    level="medium", score=0.7, rationale="Noise spike subsided"
                ),
            }
        ),
        recommendation=None,
    )
    assert valid.incident.is_real_incident is False
    assert valid.diagnosis.root_cause is None
    assert valid.recommendation is None

    with pytest.raises(ValidationError):
        _make_package(
            incident=false_alarm_incident,
            recommendation=None,
        )

    with pytest.raises(ValidationError):
        _make_package(
            incident=false_alarm_incident,
            diagnosis=base.diagnosis.model_copy(
                update={"root_cause": None, "claims": []}
            ),
            recommendation=_make_recommendation(),
        )


def test_datetimes_must_be_aware_and_normalized_to_utc():
    naive = datetime(2026, 12, 19, 12, 0)
    with pytest.raises(ValidationError):
        Signal(id="s", source="m", kind="k", summary="x", timestamp=naive)
    with pytest.raises(ValidationError):
        Evidence(id="e", source="m", kind="k", content="x", timestamp=naive)
    with pytest.raises(ValidationError):
        TimelineEvent(timestamp=naive, description="x")
    with pytest.raises(ValidationError):
        ApprovalGate(decided_at=naive)

    ist = timezone(timedelta(hours=5, minutes=30))
    aware_non_utc = datetime(2026, 12, 19, 17, 30, tzinfo=ist)
    sig = Signal(id="s", source="m", kind="k", summary="x", timestamp=aware_non_utc)
    assert sig.timestamp == _utc(12, 0)
    assert sig.timestamp.tzinfo == timezone.utc


def test_extra_fields_forbidden():
    with pytest.raises(ValidationError):
        Claim(id="c1", statement="s", evidence_ids=["ev-1"], unexpected="x")

    with pytest.raises(ValidationError):
        UsageRecord(unknown_metric=1)


def test_usage_and_security_counts_non_negative():
    with pytest.raises(ValidationError):
        UsageRecord(input_tokens=-1)
    with pytest.raises(ValidationError):
        UsageRecord(output_tokens=-1)
    with pytest.raises(ValidationError):
        UsageRecord(tool_calls=-1)
    with pytest.raises(ValidationError):
        UsageRecord(wall_clock_seconds=-0.1)
    with pytest.raises(ValidationError):
        SecuritySummary(masked_count=-1)


def test_package_json_round_trip():
    pkg = _make_package()
    raw = pkg.model_dump_json()
    restored = Package.model_validate_json(raw)
    assert restored == pkg


def test_incident_summary_accepts_unknown_severity():
    base = _make_package()
    unknown_sev = base.incident.model_copy(update={"severity": "unknown"})
    pkg = _make_package(incident=unknown_sev)
    assert pkg.incident.severity == "unknown"
