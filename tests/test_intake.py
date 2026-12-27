from __future__ import annotations

import ast
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest

from agent.intake import run_intake
from agent.investigate import _build_investigation_broker
from broker.sources import BlockedOperation
from safety.masker import MaskSession
from tests.incident_factory.cli import generate_scenario

_REPO_ROOT = Path(__file__).resolve().parent.parent


def _fixed_clock() -> datetime:
    return datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)


def test_intake_small_large_partial_and_determinism(tmp_path):
    bundle = tmp_path / "bundle"
    (bundle / "logs").mkdir(parents=True)
    (bundle / "logs" / "small.log").write_text(
        "2026-12-19T12:00:00Z INFO small file\n", encoding="utf-8"
    )
    (bundle / "logs" / "big.log").write_text(
        ("2026-12-19T12:00:00Z INFO line\n" * 4000), encoding="utf-8"
    )
    (bundle / "report.xlsx").write_bytes(b"PK\x03\x04fake")
    (bundle / "manifest.json").write_text(
        json.dumps({"timezone": "Asia/Kolkata"}), encoding="utf-8"
    )
    (bundle / "signal.json").write_text(
        json.dumps({"summary": "Latency elevated"}), encoding="utf-8"
    )

    l1, r1 = run_intake(bundle, MaskSession(), clock=_fixed_clock, max_file_bytes=4096)
    l2, r2 = run_intake(bundle, MaskSession(), clock=_fixed_clock, max_file_bytes=4096)

    assert [e.model_dump(mode="json") for e in l1.all()] == [
        e.model_dump(mode="json") for e in l2.all()
    ]
    assert r1.ingested_evidence_ids == r2.ingested_evidence_ids
    assert r1.timezone_hint == "Asia/Kolkata"
    assert r1.timezone_hint_applied is True
    assert r1.tool_call_count > 0
    assert len(r1.audit_log) == r1.tool_call_count
    assert any(d.path == "logs/big.log" and "partially read" in d.reason for d in r1.deferred)
    assert any(e.metadata.get("truncated_file") is True for e in l1.all())
    assert any(u.path == "report.xlsx" for u in r1.unparsed)


def test_intake_respects_total_cap_and_includes_git(tmp_path):
    bundle = generate_scenario("sql_error_dev", output_dir=tmp_path / "sql_error_dev")
    ledger, report = run_intake(
        bundle,
        MaskSession(),
        repo_root=_REPO_ROOT,
        clock=_fixed_clock,
    )
    assert ledger.all()
    assert report.git_repos
    assert any(e.kind == "git_commit" for e in ledger.all())
    assert report.total_bytes_ingested <= report.budget_total_bytes


def test_intake_has_no_network_imports():
    forbidden = {"socket", "urllib", "http", "requests", "ssl", "httpx"}
    path = _REPO_ROOT / "agent" / "intake.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] not in forbidden
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert node.module.split(".")[0] not in forbidden


def _make_sqlite_db(path: Path, tables: tuple[tuple[str, str], ...]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    try:
        for name, columns in tables:
            conn.execute(f"CREATE TABLE {name} ({columns})")
        if any(name == "shipments" for name, _ in tables):
            conn.execute("INSERT INTO shipments VALUES ('S-1', 1.5)")
        conn.commit()
    finally:
        conn.close()


def test_intake_ingests_sqlite_schema_via_readonly_broker(tmp_path):
    bundle = tmp_path / "sqlite_bundle"
    db_dir = bundle / "data"
    _make_sqlite_db(
        db_dir / "events.db",
        (
            ("shipments", "shipment_id TEXT, weight_kg REAL"),
            ("carriers", "carrier_id TEXT, name TEXT"),
        ),
    )
    (bundle / "logs").mkdir(parents=True)
    (bundle / "logs" / "worker.log").write_text(
        "2026-12-19T12:00:00Z INFO worker ready\n", encoding="utf-8"
    )
    before_files = sorted(p.name for p in db_dir.iterdir())
    before_mtime = (db_dir / "events.db").stat().st_mtime_ns

    ledger, report = run_intake(
        bundle, MaskSession(), repo_root=_REPO_ROOT, clock=_fixed_clock
    )

    assert report.sqlite_sources == ("data/events.db",)
    assert not any(u.path == "data/events.db" for u in report.unparsed)
    assert sorted(p.name for p in db_dir.iterdir()) == before_files == ["events.db"]
    assert (db_dir / "events.db").stat().st_mtime_ns == before_mtime
    for suffix in ("-wal", "-shm", "-journal"):
        assert not (db_dir / f"events.db{suffix}").exists()

    by_source = {}
    for ev in ledger.all():
        by_source.setdefault(ev.source, []).append(ev)
    sqlite_ev = by_source.get("sqlite", [])
    assert sqlite_ev
    refs = [str(ev.metadata.get("reference", "")) for ev in sqlite_ev]
    assert any(ref.startswith("schema [tables") for ref in refs)
    assert any(ref.startswith("schema:shipments") for ref in refs)
    assert any(ref.startswith("schema:carriers") for ref in refs)
    blob = "\n".join(ev.content for ev in sqlite_ev)
    assert "CREATE TABLE shipments" in blob
    assert "CREATE TABLE carriers" in blob
    assert all(ev.metadata.get("sqlite_source") == "data/events.db" for ev in sqlite_ev)
    assert not any(
        ev.source == "files" and "CREATE TABLE shipments" in ev.content
        for ev in ledger.all()
    )
    assert report.total_bytes_ingested <= report.budget_total_bytes
    assert len(report.audit_log) == report.tool_call_count
    sqlite_audit = [e for e in report.audit_log if e.source == "sqlite"]
    assert len(sqlite_audit) == 3  # list + two schema reads
    assert all(e.verb in ("list", "read") for e in sqlite_audit)
    assert all(e.outcome == "allowed" for e in sqlite_audit)
    assert not any(e.verb == "query" for e in report.audit_log)


def test_intake_sqlite_table_cap_and_malformed_db(tmp_path):
    bundle = tmp_path / "sqlite_caps"
    _make_sqlite_db(
        bundle / "a.db",
        (
            ("alpha", "id TEXT"),
            ("zeta", "id TEXT"),
        ),
    )
    (bundle / "b.db").write_bytes(b"not a sqlite database file")

    ledger, report = run_intake(
        bundle,
        MaskSession(),
        repo_root=_REPO_ROOT,
        clock=_fixed_clock,
        max_sqlite_tables=1,
    )

    assert report.sqlite_sources == ("a.db",)
    assert any(
        d.path == "a.db" and "sqlite table cap reached" in d.reason
        for d in report.deferred
    )
    a_evidence = [ev for ev in ledger.all() if ev.source == "sqlite"]
    a_blob = "\n".join(ev.content for ev in a_evidence)
    assert "CREATE TABLE alpha" in a_blob
    assert "CREATE TABLE zeta" not in a_blob
    assert any(
        u.path == "b.db" and "sqlite database intake failed" in u.reason
        for u in report.unparsed
    )
    assert any("sqlite intake failed for b.db" in err for err in report.errors)
    assert report.error_count >= 1


def test_intake_sqlite_path_confinement_rejects_escaping_symlink(tmp_path):
    outside = tmp_path / "outside"
    _make_sqlite_db(outside / "leak.db", (("secrets", "token TEXT"),))
    bundle = tmp_path / "sqlite_symlink"
    (bundle / "data").mkdir(parents=True)
    (bundle / "data" / "leak.db").symlink_to(outside / "leak.db")

    ledger, report = run_intake(
        bundle, MaskSession(), repo_root=_REPO_ROOT, clock=_fixed_clock
    )

    assert report.sqlite_sources == ()
    assert any(u.path == "data/leak.db" for u in report.unparsed)
    assert not any("CREATE TABLE secrets" in ev.content for ev in ledger.all())
    assert not any(e.source == "sqlite" for e in report.audit_log)


def test_sqlite_source_registered_in_investigation_broker(tmp_path):
    bundle = tmp_path / "sqlite_investigate"
    _make_sqlite_db(
        bundle / "data" / "warehouse.db",
        (("parcels", "parcel_id TEXT, status TEXT"),),
    )
    manifest = tmp_path / "repo"
    manifest.mkdir()
    _, report = run_intake(bundle, MaskSession(), clock=_fixed_clock)
    assert report.sqlite_sources == ("data/warehouse.db",)

    broker = _build_investigation_broker(
        bundle,
        report,
        MaskSession(),
        repo_root=_REPO_ROOT,
        clock=_fixed_clock,
    )
    listed = broker.call("list", "sqlite")
    assert "parcels" in listed.content
    schema = broker.call("read", "sqlite", path="parcels")
    assert "CREATE TABLE parcels" in schema.content
    with pytest.raises(BlockedOperation):
        broker.call("query", "sqlite", sql="DROP TABLE parcels")
