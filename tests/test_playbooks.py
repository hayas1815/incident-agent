from __future__ import annotations

from pathlib import Path

import pytest

from agent.playbooks import PlaybookLoadError, load_playbooks

_REPO_ROOT = Path(__file__).resolve().parent.parent
_EXPECTED_CLASS_IDS = {
    "data_pipeline_failure",
    "schema_or_data_contract_change",
    "sql_or_transformation_error",
    "gcp_service_degradation_or_misconfiguration",
    "authentication_permissions_or_connectivity",
    "infrastructure_or_configuration_change",
    "api_failure_or_dependency_issue",
    "data_quality_or_unexpected_source_data",
    "framework_or_application_code_defect",
    "generic_fallback",
}


def test_all_ten_playbooks_load_and_stay_under_40_lines():
    pbs, warnings = load_playbooks(_REPO_ROOT / "playbooks")
    assert set(pbs.keys()) == _EXPECTED_CLASS_IDS
    assert warnings == []
    for path in sorted((_REPO_ROOT / "playbooks").glob("*.yaml")):
        line_count = len(path.read_text(encoding="utf-8").splitlines())
        assert line_count <= 40, f"{path.name} has {line_count} lines (> 40)"


def test_invalid_playbook_fails_clearly_and_unknown_source_warns(tmp_path):
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "bad.yaml").write_text("class_id: x\nunknown_field: 1\n", encoding="utf-8")
    with pytest.raises(PlaybookLoadError):
        load_playbooks(bad)

    custom = tmp_path / "custom"
    custom.mkdir()
    (custom / "new_class.yaml").write_text(
        "class_id: custom_new_class\n"
        'version: "1.0"\n'
        "description: Custom failure class.\n"
        "typical_symptoms:\n  - Custom symptom\n"
        "hypothesis_templates:\n  - Check {component}\n"
        "evidence_checklist:\n  - source: custom_telemetry\n    purpose: Inspect custom signal\n"
        "confirm_if:\n  - Confirmed\n"
        "reject_if:\n  - Rejected\n"
        "recommendation_options:\n  - Escalate\n",
        encoding="utf-8",
    )
    pbs, warnings = load_playbooks(custom)
    assert "custom_new_class" in pbs
    assert any("custom_telemetry" in w for w in warnings)
