"""Tests for Step 12 submission readiness."""

from __future__ import annotations

import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from agent.build_submission import build_submission
from agent.run import _write_outputs, run_pipeline
from agent.schema_doc import render_schema_json, render_schema_markdown
from agent.schemas import (
    ApprovalGate,
    Confidence,
    DependencyTrace,
    Diagnosis,
    IncidentSummary,
    InjectionFlag,
    InvestigationSummary,
    Package,
    SecuritySummary,
    Signal,
    UsageRecord,
)
from llm.client import GovernedClient
from llm.types import GovernedConfig, LLMBudget, ModelRequest, ModelResponse
from render.html import render_package_html
from safety.masker import MaskSession
from tests.incident_factory.cli import generate_scenario
from tests.scoring.expected_schema import ExpectedAnswer

_REPO_ROOT = Path(__file__).resolve().parent.parent
_EXPECTED_DIR = _REPO_ROOT / "tests" / "expected"
_T0 = datetime(2026, 12, 18, 6, 0, 0, tzinfo=timezone.utc)


def test_12_html_new_sections_and_empty_graph_message() -> None:
    pkg = Package(
        incident=IncidentSummary(
            id="inc_s12",
            title="Test alert",
            is_real_incident=True,
            failure_domain="other",
            severity="low",
            severity_justification="single alert",
            first_affected_component=None,
            signals=[Signal(id="S-001", source="mon", kind="alert", summary="Disk full", timestamp=_T0)],
        ),
        investigation=InvestigationSummary(dependency_trace=DependencyTrace()),
        diagnosis=Diagnosis(
            symptom="Disk full",
            root_cause=None,
            summary="Not determined.",
            claims=[],
            confidence=Confidence(level="low", score=0.15, rationale="Base 0.15; Final 0.15 (low)"),
            missing_evidence=["host logs"],
        ),
        security=SecuritySummary(
            injection_flags=[InjectionFlag(evidence_id="S-001", excerpt="x", reason="test")],
            masked_count=0,
        ),
        approval_gate=ApprovalGate(decision="PENDING"),
        usage=UsageRecord(
            model="test",
            version="1",
            config={"tool_calls_by_source": {"files": 3}, "model_calls": 1},
            tool_calls=3,
        ),
    )
    html = render_package_html(pkg)
    assert "Initial abnormal signal" in html
    assert "Affected components" in html
    assert "not available in evidence" in html
    assert "Investigation activities" in html
    assert "files=3" in html
    assert "flagged" in html


def test_12_trace_ends_with_conclusion_confidence_and_missing_evidence(tmp_path: Path) -> None:
    class _Stub:
        is_offline = True
        model_id = "stub"
        model_version = "1"
        endpoint_host: str | None = None

        def complete(self, req: ModelRequest) -> ModelResponse:
            if req.purpose == "triage":
                p: dict[str, Any] = {
                    "is_real_incident": True,
                    "real_vs_false_reason": "alert",
                    "failure_domain": "other",
                    "other_label": "unknown",
                    "severity": "unknown",
                    "severity_justification": "not available in evidence",
                    "first_affected_component": "unknown",
                    "evidence_ids": [],
                    "severity_evidence_ids": [],
                    "missing_information": [],
                }
            elif req.purpose == "diagnose":
                p = {"symptom": "timeout", "root_cause": None, "summary": "unclear", "missing_evidence": []}
            else:
                p = {"verdict": "inconclusive", "evidence_id": None, "quote": None, "reason": "n/a"}
            return ModelResponse(
                text=json.dumps(p),
                parsed=None,
                input_tokens=10,
                output_tokens=10,
                model_id="stub",
                model_version="1",
                latency_seconds=0.0,
                prompt_hash="h",
            )

    bundle = generate_scenario("weak_evidence_dev", output_dir=tmp_path / "weak")
    gov = GovernedClient(_Stub(), MaskSession(), config=GovernedConfig(), budget=LLMBudget(max_calls=10))
    pkg, inv_res, diag_bundle, stage_times = run_pipeline(
        bundle,
        {"provider": "ollama", "model": "stub", "num_ctx": 8192, "triage_context_token_budget": 5000, "seed": 0},
        repo_root=_REPO_ROOT,
        client_override=gov,
    )
    out_dir = tmp_path / "run_out"
    _write_outputs(out_dir, pkg, inv_res, diag_bundle, stage_times)
    trace = json.loads((out_dir / "trace.json").read_text(encoding="utf-8"))
    last_three = [e["step"] for e in trace["trace"][-3:]]
    assert last_three == ["diagnosis_conclusion", "confidence_rubric", "missing_evidence"]
    assert trace["trace"][-3]["detail"] == "not determined"
    assert trace["trace"][-2]["rubric_lines"]
    assert "items" in trace["trace"][-1]


def test_12_schema_docs_are_up_to_date() -> None:
    json_path = _REPO_ROOT / "docs" / "package.schema.json"
    md_path = _REPO_ROOT / "docs" / "OUTPUT_SCHEMA.md"
    assert json_path.is_file(), "Run python -m agent.schema_doc"
    assert md_path.is_file(), "Run python -m agent.schema_doc"
    assert json_path.read_text(encoding="utf-8") == render_schema_json()
    assert md_path.read_text(encoding="utf-8") == render_schema_markdown()


def test_12_submission_excludes_expected_env_and_planted_secrets(tmp_path: Path) -> None:
    out_sub = tmp_path / "submission"
    build_submission(repo_root=_REPO_ROOT, out_dir=out_sub)
    assert (out_sub / "sample_incidents.zip").is_file()
    assert (out_sub / "docs" / "OUTPUT_SCHEMA.md").is_file()
    assert (out_sub / "docs" / "USAGE_DECLARATION.md").is_file()

    planted: list[str] = []
    for p in _EXPECTED_DIR.glob("*.json"):
        exp = ExpectedAnswer.model_validate_json(p.read_text(encoding="utf-8"))
        planted.extend(exp.planted_secrets)

    # Check non-zip files inside submission/.
    for fp in out_sub.rglob("*"):
        if not fp.is_file() or fp.suffix == ".zip":
            continue
        assert fp.name != ".env" and not fp.name.startswith(".env.")
        assert not ("tests" in fp.parts and "expected" in fp.parts)
        text = fp.read_text(encoding="utf-8", errors="ignore")
        for sec in planted:
            assert sec not in text, f"planted secret leaked into {fp}"

    # Check zip entries contain no expected/ or .env files.
    with zipfile.ZipFile(out_sub / "sample_incidents.zip", "r") as zf:
        for name in zf.namelist():
            parts = Path(name).parts
            assert ".env" not in parts
            assert not ("tests" in parts and "expected" in parts)


def test_build_submission_copies_pass3_run_artifacts(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    run_dir = repo / "outputs" / "runs" / "widget_case"
    run_dir.mkdir(parents=True)
    (run_dir / "package.json").write_text("{}", encoding="utf-8")
    (run_dir / "run_manifest.json").write_text('{"manifest_version": "1"}', encoding="utf-8")
    (run_dir / "integrity.json").write_text('{"integrity_version": "1"}', encoding="utf-8")
    out = build_submission(repo_root=repo, out_dir=tmp_path / "submission")
    copied = out / "generated_outputs" / "widget_case"
    assert (copied / "package.json").is_file()
    assert (copied / "run_manifest.json").is_file()
    assert (copied / "integrity.json").is_file()
