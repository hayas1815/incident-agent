"""Pass 3 Rule 3 structural-no-hardcoding tests.

These tests guard against re-introducing incident-specific or error-message
lookup tables in production modules, and exercise the generic structural
semantics helpers that replaced them.
"""

from __future__ import annotations

import ast
import json
from datetime import datetime, timezone
from pathlib import Path

from adapters.semantics import (
    classify_action_value,
    failure_fragment,
    failure_message,
    failure_signal_rank,
    identifier_variants,
    is_audit_evidence,
    is_change_evidence,
    is_recovery_evidence,
    schema_failure_present,
    strip_log_prefix,
)
from agent.diagnose import (
    _change_claim_sort_key,
    _change_phrase,
    _error_phrase,
    _is_weak_model_quote,
)
from agent.schemas import Claim, Evidence

_REPO_ROOT = Path(__file__).resolve().parent.parent
_RUNTIME_DIRS = ("agent", "adapters", "graph", "llm", "safety", "broker")

# Incident-specific error phrases that existed in pre-Pass-3 keyword tables.
_FORBIDDEN_ERROR_STRINGS = (
    "access denied",
    "permission denied",
    "invalid_grant",
    "key disabled",
    "divide by zero",
    "division by zero",
    "cannot divide by zero",
    "no matching signature",
    "outofmemory",
    "java heap space",
    "connection pool exhausted",
)


def _synthetic_ev(kind: str, content: str, metadata: dict | None = None) -> Evidence:
    return Evidence(
        id="E-001",
        source="files",
        kind=kind,
        content=content,
        metadata=metadata or {},
    )


def test_runtime_code_contains_no_incident_or_error_string_tables() -> None:
    violations: list[str] = []
    for dirname in _RUNTIME_DIRS:
        base = _REPO_ROOT / dirname
        for path in sorted(base.rglob("*.py")):
            text = path.read_text(encoding="utf-8")
            tree = ast.parse(text, filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    low = node.value.lower()
                    for phrase in _FORBIDDEN_ERROR_STRINGS:
                        if phrase in low:
                            violations.append(
                                f"{path.relative_to(_REPO_ROOT)}:{node.lineno}: {phrase!r} in {node.value!r}"
                            )
    assert violations == []


def test_runtime_code_does_not_import_expected_answers_or_scenario_factory() -> None:
    for dirname in _RUNTIME_DIRS:
        base = _REPO_ROOT / dirname
        for path in sorted(base.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        assert alias.name.split(".")[0] not in {"tests", "incident_factory"}
                elif isinstance(node, ast.ImportFrom) and node.module:
                    assert node.module.split(".")[0] not in {"tests", "incident_factory"}
            rel = path.relative_to(_REPO_ROOT).as_posix()
            if rel != "agent/bundle_guard.py":
                assert "tests/expected" not in path.read_text(encoding="utf-8")


def test_failure_ranking_uses_structure_not_error_vocabulary() -> None:
    structured = _synthetic_ev(
        "json_record",
        json.dumps(
            {
                "component": "widget_loader",
                "severity": "ERROR",
                "errorResult": {"message": "Zorp quux failed with code 77", "reason": "arbitrary"},
            }
        ),
    )
    error_log = _synthetic_ev(
        "log_chunk",
        "2031-01-02T03:04:05Z ERROR widget_loader Something completely novel happened",
        {"levels": ["ERROR"]},
    )
    failed_status = _synthetic_ev(
        "json_record",
        json.dumps({"task": "widget_loader", "state": "failed"}),
    )
    warn_log = _synthetic_ev(
        "log_chunk",
        "2031-01-02T03:04:05Z WARN widget_loader mild oddity",
        {"levels": ["WARN"]},
    )

    assert failure_message(structured) == "Zorp quux failed with code 77"
    assert failure_message(error_log) is None
    ranks = [
        failure_signal_rank(ev)
        for ev in (structured, error_log, failed_status, warn_log)
    ]
    assert ranks == sorted(ranks)
    assert ranks[0] < ranks[1] < ranks[2] < ranks[3]

    frag = failure_fragment(
        error_log,
        "2031-01-02T03:04:05Z ERROR widget_loader First message\n"
        "2031-01-02T03:04:06Z ERROR widget_loader Second message",
    )
    assert frag == "Second message"
    assert strip_log_prefix("2031-01-02T03:04:05Z ERROR widget_loader Second message") == "Second message"
    assert (
        strip_log_prefix("7 2031-01-02T03:04:05Z ERROR widget_loader Second message")
        == "Second message"
    )


def test_action_and_identifier_classification_is_generic() -> None:
    assert classify_action_value("DisableServiceAccountKey") == "remove"
    assert classify_action_value("GrantRoleToPrincipal") == "add"
    assert classify_action_value("RotateCredential") == "modify"
    assert classify_action_value("REMOVE") == "remove"
    assert identifier_variants("widget_loader_sql") >= {"widget_loader_sql", "widget_loader"}

    audit = _synthetic_ev(
        "json_record",
        json.dumps(
            {
                "methodName": "DisableServiceAccountKey",
                "resourceName": "projects/p/serviceAccounts/sa@p.iam.gserviceaccount.com/keys/key7",
                "status": "KEY_DISABLED",
            }
        ),
    )
    assert is_audit_evidence(audit)
    assert is_change_evidence(audit)

    recovery = _synthetic_ev(
        "log_chunk",
        "2031-01-02T03:06:00Z INFO widget_loader All nodes healthy HTTP 204",
        {"levels": ["INFO"]},
    )
    assert is_recovery_evidence(recovery)

    schema_err = _synthetic_ev(
        "json_record",
        json.dumps({"message": "Field widget_key not found in source file"}),
    )
    assert schema_failure_present(schema_err)


def test_claim_phrase_extraction_is_structural() -> None:
    audit_ev = _synthetic_ev(
        "json_record",
        json.dumps(
            {
                "methodName": "DisableServiceAccountKey",
                "role": "roles/custom.arbitraryViewer",
                "resourceName": "projects/p/serviceAccounts/worker@example.invalid/keys/k1",
                "status": "DISABLED",
            }
        ),
    )
    claim = Claim(
        id="C1",
        statement="Corroborating json_record evidence (E-001)",
        evidence_ids=["E-001"],
        quote='"methodName": "DisableServiceAccountKey"',
    )
    by_id = {"E-001": audit_ev}
    phrase, ref = _change_phrase(claim, by_id)
    assert "DisableServiceAccountKey" in phrase
    assert "arbitraryViewer" in phrase
    assert "disabled/revoked" in phrase
    assert ref == ""

    err_ev = _synthetic_ev(
        "json_record",
        json.dumps({"severity": "ERROR", "message": "Unexpected frobnicator state 42"}),
    )
    err_claim = Claim(
        id="C2",
        statement="Symptom json_record evidence (E-001)",
        evidence_ids=["E-001"],
        quote="Unexpected frobnicator state 42",
    )
    assert _error_phrase(err_claim, {"E-001": err_ev}) == "Unexpected frobnicator state 42"


def test_weak_quote_detection_uses_json_structure() -> None:
    assert _is_weak_model_quote('{"timestamp": "2031-01-02T03:04:05Z"}') is True
    # JSON quotes are always re-extracted deterministically by code.
    assert _is_weak_model_quote('{"message": "widget failure detail"}') is True
    assert _is_weak_model_quote("plain log line with useful detail") is False

def test_alert_summary_does_not_outrank_detailed_error_log() -> None:
    alert = _synthetic_ev(
        "json_record",
        json.dumps(
            {
                "component": "dispatch_pool",
                "level": "critical",
                "summary": "Latency objective breached for dispatch_pool",
            }
        ),
    )
    error_log = _synthetic_ev(
        "log_chunk",
        "2031-01-02T03:04:05Z ERROR dispatch_pool queue saturated at worker_threads=3; requests deferred",
        {"levels": ["ERROR"]},
    )
    quality = _synthetic_ev(
        "json_record",
        json.dumps(
            {
                "component": "settlement_feed",
                "message": "Quality rule failed: negative amount in settlement_feed (record r1)",
                "severity": "ERROR",
                "status": "failed",
            },
            indent=2,
            sort_keys=True,
        ),
    )
    assert failure_signal_rank(error_log) < failure_signal_rank(alert)
    # A truncated/joined JSON quote that only exposes the severity token must not
    # hide the canonical structured message field.
    truncated_quote = '{"component": "settlement_feed", "message": "Quality rule failed: negat'
    frag = failure_fragment(quality, truncated_quote)
    assert "negative amount" in frag
    assert "amount" in frag


def test_change_claim_ordering_prefers_latest_equivalent_change() -> None:
    from datetime import timedelta

    by_id = {
        "E-001": _synthetic_ev(
            "json_record",
            json.dumps({"action": "SET", "role": "roles/browser", "timestamp": "2031-01-02T03:00:00Z"}),
            {"action": "SET", "reference": "audit/change.json [record 1]"},
        ).model_copy(
            update={"id": "E-001", "timestamp": datetime(2031, 1, 2, 3, 0, tzinfo=timezone.utc)}
        ),
        "E-002": _synthetic_ev(
            "json_record",
            json.dumps({"action": "DELETE", "role": "roles/storage.objectViewer", "timestamp": "2031-01-02T03:20:00Z"}),
            {"action": "DELETE", "reference": "audit/change.json [record 2]"},
        ).model_copy(
            update={"id": "E-002", "timestamp": datetime(2031, 1, 2, 3, 20, tzinfo=timezone.utc)}
        ),
    }
    claims = [
        Claim(id="C1", statement="first audit event", evidence_ids=["E-001"], quote='"action": "SET"'),
        Claim(id="C2", statement="later audit event", evidence_ids=["E-002"], quote='"action": "DELETE"'),
    ]
    ordered = sorted(
        claims,
        key=lambda c: _change_claim_sort_key(c, by_id, schema_mismatch_present=False),
    )
    assert [c.id for c in ordered] == ["C2", "C1"]
