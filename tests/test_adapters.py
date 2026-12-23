from __future__ import annotations

import ast
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from adapters import AdapterRegistry, default_registry
from adapters.config_adapter import ConfigAdapter
from adapters.csv_adapter import CsvAdapter
from adapters.git_adapter import GitAdapter
from adapters.json_adapter import JsonAdapter
from adapters.log_adapter import LogAdapter
from adapters.text_adapter import TextAdapter
from adapters.timestamps import parse_timestamp_in_line
from broker.sources import RetrievalResult


def _result(content: str, reference: str = "file.txt", *, source: str = "files", truncated: bool = False) -> RetrievalResult:
    return RetrievalResult(
        source_name=source,
        reference=reference,
        content=content,
        truncated=truncated,
        retrieved_at=datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc),
    )


@pytest.mark.parametrize(
    "line,expected_iso,expected_assumed",
    [
        ("2026-12-19T14:22:33Z INFO started", "2026-12-19T14:22:33+00:00", False),
        ("2026-12-19T19:52:33+05:30 INFO started", "2026-12-19T14:22:33+00:00", False),
        ("2026-12-19 14:22:33 ERROR boom", "2026-12-19T14:22:33+00:00", True),
        ("Dec 19 14:22:33 host app: ok", "2026-12-19T14:22:33+00:00", True),
        ("1766154153 INFO epoch sec", "2025-12-19T14:22:33+00:00", False),
        ("1766154153000 INFO epoch ms", "2025-12-19T14:22:33+00:00", False),
        ("ts=1766154153 msg=ok", "2025-12-19T14:22:33+00:00", False),
        ("timestamp: 1766154153000 ok", "2025-12-19T14:22:33+00:00", False),
    ],
)
def test_timestamp_parsing_and_timezone_assumed(line, expected_iso, expected_assumed):
    parsed = parse_timestamp_in_line(line, default_year=2026)
    assert parsed is not None
    dt, assumed = parsed
    assert dt.isoformat() == expected_iso
    assert assumed is expected_assumed


@pytest.mark.parametrize("line", ["bytes=1766000000", "id=1766000000", "ts=123456789012"])
def test_epoch_negative_cases_produce_no_timestamp(line):
    assert parse_timestamp_in_line(line) is None


def test_log_chunking_contiguous_ranges_and_levels():
    lines = [f"2026-12-19T12:{i // 60:02d}:{i % 60:02d}Z ERROR item {i}" for i in range(120)]
    res = _result("\n".join(lines), reference="app.log [bytes 0..5000]")
    drafts = LogAdapter().parse(res)
    assert len(drafts) == 3
    assert drafts[0].reference == "app.log [bytes 0..5000] [lines 1-50]"
    assert drafts[1].reference == "app.log [bytes 0..5000] [lines 51-100]"
    assert drafts[2].reference == "app.log [bytes 0..5000] [lines 101-120]"
    assert drafts[0].metadata["levels"] == ["ERROR"]
    assert "first_timestamp" in drafts[0].metadata
    assert "last_timestamp" in drafts[0].metadata


def test_search_result_preserves_original_line_numbers():
    body = (
        "--- app.log [lines 1-5] ---\n"
        "1  line1\n"
        "2  line2\n"
        "3> 2026-12-19 12:00:00 ERROR target\n"
        "4  line4\n"
        "5  line5\n"
    )
    res = _result(body, reference=". [lines 1-5]")
    drafts = LogAdapter().parse(res)
    assert len(drafts) == 1
    assert drafts[0].reference == "app.log [lines 1-5]"
    assert drafts[0].metadata["timezone_assumed"] == "UTC"


def test_paged_read_reference_preserves_original_byte_offset():
    lines = [f"2026-12-19T12:00:{i:02d}Z INFO paged line {i}" for i in range(60)]
    res = _result("\n".join(lines), reference="app.log [bytes 200..2500]")
    drafts = LogAdapter().parse(res)
    assert len(drafts) == 2
    assert drafts[0].reference == "app.log [bytes 200..2500] [lines 1-50]"
    assert drafts[1].reference == "app.log [bytes 200..2500] [lines 51-60]"


def test_json_unknown_extension_jsonl_and_nested_audit_record():
    registry = default_registry()
    nested = {
        "timestamp": "2026-12-19T12:00:00Z",
        "severity": "ERROR",
        "protoPayload": {
            "methodName": "SetIamPolicy",
            "authenticationInfo": {
                "principalEmail": "user@example.com",
            },
            "resourceName": "projects/demo/datasets/orders",
        },
    }
    res = _result(json.dumps(nested), reference="mystery_blob.dat")
    assert registry.select(res.reference, res.content).name == "json"
    drafts = registry.parse(res)
    assert len(drafts) == 1
    assert drafts[0].metadata["severity"] == "ERROR"
    assert drafts[0].metadata["action"] == "SetIamPolicy"
    assert drafts[0].metadata["actor"] == "user@example.com"
    assert drafts[0].metadata["component"] == "projects/demo/datasets/orders"

    # Paged & truncated JSONL drops partial first and last records.
    jsonl = "\n".join(
        [
            '{"partial": true}',
            '{"id": 1, "ts": "2026-12-19T12:01:00Z"}',
            '{"id": 2, "ts": "2026-12-19T12:02:00Z"}',
            '{"partial_end": true}',
        ]
    )
    paged = _result(jsonl, reference="events.jsonl [bytes 120..500]", truncated=True)
    jsonl_drafts = JsonAdapter().parse(paged)
    assert len(jsonl_drafts) == 2
    assert jsonl_drafts[0].metadata["partial_records_dropped"] == 2

    # SQL query result parses as sql_row records.
    sql_res = _result('[{"id": 1, "msg": "ok"}]', reference="query [rows 0..1]: SELECT 1")
    sql_drafts = registry.parse(sql_res)
    assert len(sql_drafts) == 1
    assert sql_drafts[0].kind == "sql_row"


def test_very_deep_json_does_not_crash():
    deep = "[" * 2000 + "1" + "]" * 2000
    res = _result(deep, reference="deep.json")
    drafts = JsonAdapter().parse(res)
    assert len(drafts) == 1
    reason = drafts[0].metadata.get("fallback_reason", "")
    assert "recursionerror" in reason.lower() or "recursion_error" in reason.lower() or "memoryerror" in reason.lower()


def test_large_and_malformed_json_do_not_hang_or_crash():
    large = json.dumps([{"id": i, "msg": "x" * 64} for i in range(5000)])
    res = _result(large, reference="large.json")
    drafts = JsonAdapter().parse(res)
    assert drafts
    # Registry boundary catches unexpected adapter crashes cleanly.
    class _CrashAdapter:
        name = "crash"

        def score(self, reference: str, text: str) -> float:
            return 1.0

        def parse(self, result: RetrievalResult):
            raise RuntimeError("boom")

    safe_drafts = AdapterRegistry([_CrashAdapter(), TextAdapter()]).parse(_result("hello"))
    assert len(safe_drafts) == 1
    assert safe_drafts[0].metadata["fallback_reason"] == "crash_error:RuntimeError"


def test_csv_preserves_header_and_drops_partial_on_paged_read():
    csv_text = "id,service,status\n1,api,ok\n2,worker,fail\n3,db,ok\n"
    res = _result(csv_text, reference="report.csv [bytes 0..100]")
    drafts = CsvAdapter(max_rows_per_draft=2).parse(res)
    assert len(drafts) == 2
    assert drafts[0].metadata["header"] == ["id", "service", "status"]
    assert drafts[0].reference == "report.csv [bytes 0..100] [rows 1-2]"
    assert drafts[1].reference == "report.csv [bytes 0..100] [rows 3-3]"

    paged = _result(csv_text, reference="report.csv [bytes 50..100]", truncated=True)
    paged_drafts = CsvAdapter().parse(paged)
    assert len(paged_drafts) == 1
    assert paged_drafts[0].metadata["partial_records_dropped"] == 2


def test_config_adapter_yaml_safety_and_alias_bomb():
    yaml_mod = pytest.importorskip("yaml")
    assert yaml_mod is not None

    obj_tag = "!!python/object/apply:os.system ['echo pwned']"
    drafts = ConfigAdapter().parse(_result(obj_tag, reference="bad.yaml"))
    assert len(drafts) == 1
    assert "fallback_reason" in drafts[0].metadata

    bomb = (
        "a: &a ['x', 'x']\n"
        "b: &b [*a, *a]\n"
        "c: &c [*b, *b]\n"
    )
    bomb_drafts = ConfigAdapter().parse(_result(bomb, reference="bomb.yaml"))
    assert len(bomb_drafts) == 1
    assert bomb_drafts[0].metadata["fallback_reason"] == "yaml_aliases_or_anchors_rejected"

    normal = "service: api\ntimeout: 30\n"
    ok_drafts = ConfigAdapter().parse(_result(normal, reference="app.yaml"))
    assert ok_drafts[0].kind == "config"
    assert ok_drafts[0].metadata["top_level_keys"] == ["service", "timeout"]


def test_git_adapter_parses_commits():
    log_text = (
        "commit a1b2c3d4e5f60718293a4b5c6d7e8f9012345678\n"
        "Author: Alice <alice@example.com>\n"
        "Date:   Sat Dec 19 12:00:00 2026 +0000\n"
        "\n"
        "    Lower timeout\n"
        "\n"
        "commit b1b2c3d4e5f60718293a4b5c6d7e8f9012345678\n"
        "Author: Bob <bob@example.com>\n"
        "Date:   Sat Dec 19 11:00:00 2026 +0000\n"
        "\n"
        "    Initial commit\n"
    )
    res = _result(log_text, reference="git log -n2 HEAD @ a1b2c3d4e5f6", source="git")
    drafts = GitAdapter().parse(res)
    assert len(drafts) == 2
    assert drafts[0].kind == "git_commit"
    assert drafts[0].metadata["sha"].startswith("a1b2c3d4")
    assert drafts[0].timestamp == datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)


def test_binary_input_produces_unparsed_binary():
    res = _result("\x00\x01\x02\x03binary", reference="dump.bin")
    drafts = default_registry().parse(res)
    assert len(drafts) == 1
    assert drafts[0].kind == "unparsed_binary"


def test_registry_tie_break_is_deterministic():
    class _Stub:
        def __init__(self, name: str) -> None:
            self.name = name

        def score(self, reference: str, text: str) -> float:
            return 0.5

        def parse(self, result: RetrievalResult):
            return []

    reg = AdapterRegistry([_Stub("zeta"), _Stub("alpha")])
    assert reg.select("x", "y").name == "alpha"


def test_adapters_have_no_io_imports_or_open():
    forbidden = {
        "os",
        "sys",
        "io",
        "pathlib",
        "subprocess",
        "socket",
        "urllib",
        "http",
        "requests",
        "shutil",
    }
    adapters_dir = Path(__file__).resolve().parent.parent / "adapters"
    py_files = sorted(adapters_dir.glob("*.py"))
    assert py_files
    for path in py_files:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in forbidden, f"{path.name}: {alias.name}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert node.module.split(".")[0] not in forbidden, f"{path.name}: {node.module}"
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert node.func.id != "open", f"{path.name}: open() forbidden"
