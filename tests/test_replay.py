"""Deterministic replay manifest, envelope integrity, and pipeline replay tests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from agent.run import (
    _write_outputs,
    deterministic_package_payload,
    run_pipeline,
    verify_replay,
)
from agent.schemas import Package
from llm.client import (
    ReplayModel,
    ScriptedModel,
    compute_prompt_hash,
)
from llm.types import (
    GovernedConfig,
    ModelMessage,
    ModelRequest,
    ProviderError,
)
from llm.prompting import load_prompt_template
from tests.incident_factory.cli import generate_scenario

_REPO_ROOT = Path(__file__).resolve().parent.parent


def _response_payload(request: ModelRequest) -> dict[str, Any]:
    if request.purpose == "triage":
        return {
            "is_real_incident": True,
            "real_vs_false_reason": "scripted failure observed",
            "failure_domain": "other",
            "other_label": "unknown",
            "runner_up_domain": None,
            "severity": "unknown",
            "severity_justification": "not available in evidence",
            "first_affected_component": "unknown",
            "evidence_ids": [],
            "severity_evidence_ids": [],
            "missing_information": [],
        }
    if request.purpose == "diagnose":
        return {
            "symptom": "scripted symptom",
            "root_cause": None,
            "summary": "scripted summary",
            "missing_evidence": ["scripted missing evidence"],
        }
    return {
        "verdict": "inconclusive",
        "evidence_id": None,
        "quote": None,
        "reason": "scripted",
    }


def _scripted_model() -> ScriptedModel:
    def _handler(request: ModelRequest) -> str:
        return json.dumps(_response_payload(request))

    return ScriptedModel(_handler, model_id="replay-test-model", model_version="1.2.3")


def _base_cfg() -> dict[str, Any]:
    return {
        "provider": "ollama",
        "model": "replay-test-model",
        "num_ctx": 8192,
        "triage_context_token_budget": 5000,
        "seed": 7,
    }


def _make_builder(monkeypatch: pytest.MonkeyPatch):
    import agent.run as run_mod

    def _build(cfg, *, record_path=None, replay_path=None, manifest=None,
               expected_manifest=None, allow_manifest_mismatch=False):
        if replay_path is not None:
            inner = ReplayModel(
                replay_path,
                mode="replay",
                expected_manifest=expected_manifest,
                allow_manifest_mismatch=allow_manifest_mismatch,
            )
        else:
            base = _scripted_model()
            if record_path is not None:
                inner = ReplayModel(
                    record_path,
                    mode="record",
                    inner=base,
                    manifest=manifest,
                )
            else:
                inner = base
        return inner, GovernedConfig(seed=int(cfg.get("seed", 0)))

    monkeypatch.setattr(run_mod, "_build_client_from_config", _build)


def test_pipeline_record_replay_is_deterministic_and_writes_manifests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_builder(monkeypatch)
    bundle = generate_scenario("sql_error_dev", output_dir=tmp_path / "sql_error_dev")
    replay_file = tmp_path / "replay.json"
    cfg = _base_cfg()

    pkg_record, inv_record, diag_record, times_record = run_pipeline(
        bundle,
        cfg,
        repo_root=_REPO_ROOT,
        record_path=replay_file,
    )
    envelope = json.loads(replay_file.read_text(encoding="utf-8"))
    assert envelope["replay_format_version"] == 1
    assert envelope["model"] == {"model_id": "replay-test-model", "model_version": "1.2.3"}
    assert envelope["responses_sha256"]
    assert envelope["manifest"]["bundle_id"] == "sql_error_dev"
    assert envelope["manifest"]["seed"] == 7
    assert envelope["manifest"]["config_sha256"]
    assert envelope["manifest"]["prompt_template_hashes"]

    out_dir = tmp_path / "record_run"
    _write_outputs(out_dir, pkg_record, inv_record, diag_record, times_record)
    for fname in ("package.json", "trace.json", "usage.json", "reasoning.md",
                  "run_manifest.json", "integrity.json"):
        assert (out_dir / fname).is_file()
    integrity = json.loads((out_dir / "integrity.json").read_text(encoding="utf-8"))
    assert integrity["ledger"]["verified"] is True
    assert integrity["ledger"]["entry_count"] == len(pkg_record.investigation.evidence)
    assert integrity["package_sha256"]
    assert integrity["run_manifest_sha256"]
    run_manifest = json.loads((out_dir / "run_manifest.json").read_text(encoding="utf-8"))
    assert run_manifest["manifest_version"] == "1"
    assert run_manifest["replay_conditions"]["bundle_evidence_sha256"]
    assert run_manifest["model_manifest"]["model_id"] == "replay-test-model"

    pkg_replay, _, _, _ = run_pipeline(
        bundle,
        cfg,
        repo_root=_REPO_ROOT,
        replay_path=replay_file,
    )
    expected_payload = deterministic_package_payload(pkg_record)
    actual_payload = deterministic_package_payload(pkg_replay)
    assert actual_payload == expected_payload
    for ev in pkg_replay.investigation.evidence:
        prov = ev.metadata["provenance"]
        assert prov["content_sha256"]
        assert prov["entry_hash"]

    check = verify_replay(
        bundle,
        cfg,
        replay_file,
        expected_payload=expected_payload,
        repo_root=_REPO_ROOT,
    )
    assert check["schema_ok"] is True
    assert check["matches_expected"] is True
    assert check["mismatch_paths"] == []
    assert check["deterministic_package_sha256"]
    assert check["classification"] == (
        pkg_replay.diagnosis.causal_assessment.classification
        if pkg_replay.diagnosis.causal_assessment is not None
        else None
    )

    # A deliberately altered expected payload reports exact mismatch paths.
    altered = json.loads(json.dumps(expected_payload))
    altered["incident"]["severity"] = "low"
    mismatch = verify_replay(
        bundle,
        cfg,
        replay_file,
        expected_payload=altered,
        repo_root=_REPO_ROOT,
    )
    assert mismatch["matches_expected"] is False
    assert "incident.severity" in mismatch["mismatch_paths"]


def test_replay_envelope_tamper_and_manifest_mismatch_fail_closed(tmp_path: Path) -> None:
    store = tmp_path / "replay.json"
    recorder = ReplayModel(
        store,
        mode="record",
        inner=_scripted_model(),
        manifest={"manifest_version": "1", "seed": 7},
    )
    system, _ = load_prompt_template("system_base.txt")
    req = ModelRequest(
        system=system,
        messages=[ModelMessage(role="user", content="hello")],
        purpose="test",
    )
    recorder.complete(req)
    envelope = json.loads(store.read_text(encoding="utf-8"))
    assert envelope["responses_sha256"]
    assert envelope["manifest"] == {"manifest_version": "1", "seed": 7}

    # Tampered response body must fail the digest check.
    tampered = json.loads(json.dumps(envelope))
    first_key = next(iter(tampered["responses"]))
    tampered["responses"][first_key]["text"] = "tampered"
    bad_digest = tmp_path / "bad_digest.json"
    bad_digest.write_text(json.dumps(tampered), encoding="utf-8")
    with pytest.raises(ProviderError, match="digest"):
        ReplayModel(bad_digest, mode="replay")

    # Wrong manifest fails closed unless explicitly allowed.
    with pytest.raises(ProviderError, match="manifest mismatch"):
        ReplayModel(
            store,
            mode="replay",
            expected_manifest={"manifest_version": "1", "seed": 8},
        )
    allowed = ReplayModel(
        store,
        mode="replay",
        expected_manifest={"manifest_version": "1", "seed": 8},
        allow_manifest_mismatch=True,
    )
    assert allowed.complete(req).text

    # Unsupported version is rejected.
    bad_version = tmp_path / "bad_version.json"
    bad_version.write_text(
        json.dumps({"replay_format_version": 999, "responses": {}}),
        encoding="utf-8",
    )
    with pytest.raises(ProviderError, match="Unsupported replay format"):
        ReplayModel(bad_version, mode="replay")

    # Corrupt JSON is rejected.
    corrupt = tmp_path / "corrupt.json"
    corrupt.write_text("{not json", encoding="utf-8")
    with pytest.raises(ProviderError, match="unreadable"):
        ReplayModel(corrupt, mode="replay")


def test_replay_legacy_flat_store_remains_readable(tmp_path: Path) -> None:
    system, _ = load_prompt_template("system_base.txt")
    req = ModelRequest(
        system=system,
        messages=[ModelMessage(role="user", content="legacy hello")],
        purpose="test",
    )
    prompt_hash = compute_prompt_hash(req)
    legacy = {
        prompt_hash: {
            "text": '{"ok": true}',
            "parsed": None,
            "input_tokens": 1,
            "output_tokens": 2,
            "model_id": "legacy-model",
            "model_version": "0.1",
            "latency_seconds": 0.0,
            "prompt_hash": prompt_hash,
        }
    }
    legacy_path = tmp_path / "legacy_replay.json"
    legacy_path.write_text(json.dumps(legacy), encoding="utf-8")
    replayer = ReplayModel(legacy_path, mode="replay")
    resp = replayer.complete(req)
    assert resp.text == '{"ok": true}'
    assert resp.model_id == "legacy-model"
