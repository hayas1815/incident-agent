from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent.approval import apply_review
from agent.playbooks import load_playbooks
from agent.recommend import build_recommendation
from agent.schemas import (
    CausalAssessment,
    Claim,
    CorroborationSource,
    CounterfactualAssessment,
)
from agent.verifier import VerificationReport
from agent.triage import TriageResult

ROOT = Path(__file__).resolve().parent.parent


def _triage(domain: str = "sql_or_transformation_error", real: bool = True) -> TriageResult:
    return TriageResult(
        is_real_incident=real,
        real_vs_false_reason="verified incident",
        failure_domain=domain,
        severity="high",
        severity_justification="high-severity verified failure",
        first_affected_component="orders_sql",
        component_verified=True,
        grouped_signal_ids=(),
        grouping_reason="",
        playbook_ids=(domain,) if real else ("generic_fallback",),
        evidence_ids=("E-001",),
        severity_evidence_ids=("E-001",),
        missing_information=(),
        notes=(),
        fallback_reason=None,
    )


def _confirmed_assessment() -> CausalAssessment:
    return CausalAssessment(
        classification="CONFIRMED_CAUSE",
        rationale="verified change and corroborating outcome",
        root_cause_claim_ids=["C1"],
        corroboration=[CorroborationSource(kind="git_commit", source="git", evidence_ids=["E-001"])],
        counterfactual=CounterfactualAssessment(
            status="NOT_TESTABLE",
            rationale="no baseline evidence",
        ),
        ordering_status="ok",
        eligible_for_remediation=True,
    )


def _verified() -> VerificationReport:
    return VerificationReport(
        verified_claims=(Claim(id="C1", statement="orders SQL expression changed", evidence_ids=["E-001"], quote="-JOIN x"),),
        root_cause_verified=True,
        effective_root_cause="orders_sql expression changed",
        causal_assessment=_confirmed_assessment(),
    )


def test_recommendation_is_generic_grounded_and_not_applied() -> None:
    playbooks, _ = load_playbooks(ROOT / "playbooks")
    rec = build_recommendation(
        _triage(),
        _verified(),
        playbooks["sql_or_transformation_error"],
        evidence_ids=["E-001", "E-001"],
    )
    assert rec is not None
    assert rec.status == "PROPOSED_NOT_APPLIED"
    assert rec.target == "orders_sql"
    assert rec.action_type in {"code", "config", "infrastructure", "permission", "data_correction", "wait", "escalate", "other"}
    assert rec.risks
    assert rec.validation_plan
    assert rec.rollback
    assert rec.evidence_ids == ["E-001"]


def test_recommendation_absent_for_false_alarm_or_unverified_root() -> None:
    playbooks, _ = load_playbooks(ROOT / "playbooks")
    assert build_recommendation(_triage(real=False), _verified(), playbooks["generic_fallback"]) is None
    unverified = VerificationReport(
        verified_claims=(Claim(id="C1", statement="symptom", evidence_ids=["E-001"], quote="-JOIN x"),),
        root_cause_verified=False,
    )
    assert build_recommendation(_triage(), unverified, playbooks["sql_or_transformation_error"]) is None


def test_approval_decision_is_separate_and_never_applies(tmp_path: Path) -> None:
    pkg = tmp_path / "package.json"
    pkg.write_text(json.dumps({
        "incident": {"id": "demo"},
        "recommendation": {"id": "R-001", "status": "PROPOSED_NOT_APPLIED"},
        "approval_gate": {"decision": "PENDING"},
    }), encoding="utf-8")
    record = apply_review(pkg, decision="approve", reviewer="Asha", notes="validated in staging")
    assert record.package_id == "demo"
    assert record.decision == "approve"
    assert record.status == "PROPOSED_NOT_APPLIED"
    assert (tmp_path / "approval.json").exists()


def test_approval_rejects_invalid_decision_or_reviewer(tmp_path: Path) -> None:
    pkg = tmp_path / "package.json"
    pkg.write_text(json.dumps({
        "incident": {"id": "demo"},
        "recommendation": {"id": "R-001"},
        "approval_gate": {"decision": "PENDING"},
    }), encoding="utf-8")
    for kwargs in ({"decision": "apply", "reviewer": "Asha"}, {"decision": "reject", "reviewer": "  "}):
        try:
            apply_review(pkg, **kwargs)
            raise AssertionError("invalid review must fail")
        except ValueError:
            pass


def test_approval_rejects_missing_or_non_proposed_recommendation(tmp_path: Path) -> None:
    for i, recommendation in enumerate((None, {"id": "R-001", "status": "APPLIED"})):
        case_dir = tmp_path / f"case-{i}"
        case_dir.mkdir()
        pkg = case_dir / "package.json"
        pkg.write_text(json.dumps({
            "incident": {"id": "demo"},
            "recommendation": recommendation,
            "approval_gate": {"decision": "PENDING"},
        }), encoding="utf-8")
        with pytest.raises(ValueError, match="PROPOSED_NOT_APPLIED"):
            apply_review(pkg, decision="approve", reviewer="Asha")
        assert not pkg.with_name("approval.json").exists()


def test_level2_cli_explain_missing_package_is_a_clean_error(tmp_path: Path, capsys) -> None:
    from agent.level2_cli import main

    missing = tmp_path / "missing" / "package.json"
    assert main(["explain", str(missing)]) == 1
    out = capsys.readouterr().out
    assert "ERROR: package not found" in out
    assert "Traceback" not in out
