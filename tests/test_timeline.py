from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from adapters.timestamps import parse_timestamp_in_line_detailed
from agent.bundle import load_bundle
from agent.bundle_guard import make_bundle_source
from agent.ledger import EvidenceLedger
from agent.schemas import Evidence
from broker.broker import ReadOnlyBroker
from broker.git_source import GitReadOnlySource
from broker.sources import RetrievalResult
from graph.timeline import (
    MAX_DESCRIPTION_LEN,
    build_timeline,
    change_candidates,
    events_before,
    events_between,
    ordering_caveats,
    timeline_to_json,
)
from safety.masker import MaskSession
from tests.incident_factory.cli import generate_scenario


def _fixed_clock() -> datetime:
    return datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)


def _ingest_scenario(
    tmp_path: Path,
    scenario_id: str,
    *,
    use_manifest_tz: bool = False,
) -> tuple[EvidenceLedger, str | None]:
    bundle = generate_scenario(scenario_id, output_dir=tmp_path / scenario_id)
    session = MaskSession()
    file_src = make_bundle_source(bundle, clock=_fixed_clock)
    broker = ReadOnlyBroker({"files": file_src}, session, clock=_fixed_clock)
    inv = load_bundle(str(bundle), broker)

    tz_hint = inv.timezone_hint if use_manifest_tz else None
    ledger = EvidenceLedger(session, clock=_fixed_clock, default_timezone=tz_hint)
    for entry in inv.entries:
        if entry.parsed:
            ledger.ingest(broker.call("read", "files", path=entry.path))

    for repo_rel in inv.git_repos:
        repo_path = bundle if repo_rel == "." else bundle / repo_rel
        git_src = GitReadOnlySource(repo_path, root=bundle, name="git", clock=_fixed_clock)
        git_broker = ReadOnlyBroker({"git": git_src}, session, clock=_fixed_clock)
        ledger.ingest(git_broker.call("list", "git", op="log", flags=["-p"], limit=50))
    return ledger, inv.timezone_hint


def test_auth_perm_held_without_and_with_manifest_timezone_hint(tmp_path):
    # (a) WITHOUT hint: naive IST cause (14:25:00) is misread as 14:25Z,
    # so explicit UTC failure (09:10:10Z) sorts BEFORE its cause.
    ledger_no_hint, hint = _ingest_scenario(tmp_path / "no_hint", "auth_perm_held", use_manifest_tz=False)
    assert hint == "Asia/Kolkata"
    ev_no_hint = ledger_no_hint.all()
    timeline_no_hint, _ = build_timeline(ev_no_hint)
    audit_no_hint = next(e for e in ev_no_hint if "sa_keys.jsonl" in str(e.metadata.get("reference", "")))
    fail_no_hint = next(e for e in ev_no_hint if "spark_driver.log" in str(e.metadata.get("reference", "")))

    assert fail_no_hint.timestamp < audit_no_hint.timestamp
    idx_audit_nh = next(i for i, e in enumerate(timeline_no_hint) if audit_no_hint.id in e.evidence_ids)
    idx_fail_nh = next(i for i, e in enumerate(timeline_no_hint) if fail_no_hint.id in e.evidence_ids)
    assert idx_fail_nh < idx_audit_nh

    caveats_no_hint = ordering_caveats(ev_no_hint)
    assert any("Mixed timezone basis" in c and "uncertain" in c for c in caveats_no_hint)

    # (c, part 1) change_candidates excludes the cause without the hint.
    cands_no_hint = change_candidates(
        timeline_no_hint, ev_no_hint, fail_no_hint.timestamp, timedelta(hours=1)
    )
    assert all(audit_no_hint.id not in c.event.evidence_ids for c in cands_no_hint)

    # (b) WITH manifest hint: IST 14:25:00 -> 08:55:00Z, which PRECEDES 09:10:10Z failure.
    ledger_hint, _ = _ingest_scenario(tmp_path / "with_hint", "auth_perm_held", use_manifest_tz=True)
    ev_hint = ledger_hint.all()
    timeline_hint, untimed_hint = build_timeline(ev_hint)
    audit_ev = next(e for e in ev_hint if "sa_keys.jsonl" in str(e.metadata.get("reference", "")))
    fail_ev = next(e for e in ev_hint if "spark_driver.log" in str(e.metadata.get("reference", "")))

    assert audit_ev.metadata["timezone_assumed"] == "Asia/Kolkata (manifest hint)"
    assert audit_ev.timestamp < fail_ev.timestamp

    # Caveat says uncertainty is reduced by the manifest hint (exactly once).
    caveats_hint = ordering_caveats(ev_hint)
    matching_caveat = next(c for c in caveats_hint if "reduced by manifest hint" in c)
    assert "Asia/Kolkata" in matching_caveat
    assert matching_caveat.lower().count("manifest hint") == 1
    assert all("ordering between the groups is uncertain" not in c for c in caveats_hint)

    idx_audit = next(i for i, e in enumerate(timeline_hint) if audit_ev.id in e.evidence_ids)
    idx_fail = next(i for i, e in enumerate(timeline_hint) if fail_ev.id in e.evidence_ids)
    assert idx_audit < idx_fail

    # (c, part 2) change_candidates includes the cause with the hint.
    cands_hint = change_candidates(
        timeline_hint, ev_hint, fail_ev.timestamp, timedelta(hours=1)
    )
    assert any(audit_ev.id in c.event.evidence_ids for c in cands_hint)

    # Determinism check.
    t2, u2 = build_timeline(ev_hint)
    assert timeline_to_json(timeline_hint, untimed_hint) == timeline_to_json(t2, u2)


def test_explicit_and_epoch_timestamps_not_shifted_and_invalid_zone_and_dst():
    explicit = parse_timestamp_in_line_detailed(
        "2026-12-19T12:00:00Z INFO ok",
        default_timezone="Asia/Kolkata",
    )
    assert explicit is not None
    assert explicit.dt == datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
    assert explicit.timezone_assumed is None

    epoch = parse_timestamp_in_line_detailed(
        "1766154153 INFO epoch",
        default_timezone="Asia/Kolkata",
    )
    assert epoch is not None
    assert epoch.dt == datetime.fromtimestamp(1766154153, tz=timezone.utc)
    assert epoch.timezone_assumed is None

    invalid = parse_timestamp_in_line_detailed(
        "2026-12-19 12:00:00 INFO bad tz",
        default_timezone="Not/A_Real_Zone",
    )
    assert invalid is not None
    assert invalid.timezone_error is not None
    assert invalid.timezone_assumed == "UTC"

    # DST-ambiguous time (America/New_York fall back on 2026-11-01 01:30:00).
    dst = parse_timestamp_in_line_detailed(
        "2026-11-01 01:30:00 INFO fall back",
        default_timezone="America/New_York",
    )
    assert dst is not None
    if dst.timezone_error is None:
        assert dst.timezone_note == "dst_ambiguous_fold_0"


def test_ledger_dedup_includes_effective_timezone():
    res = RetrievalResult(
        source_name="logs",
        reference="app.log",
        content="2026-12-19 12:00:00 INFO hello\n",
        truncated=False,
        retrieved_at=_fixed_clock(),
    )
    ledger = EvidenceLedger(MaskSession(), clock=_fixed_clock)
    e_utc = ledger.ingest(res, default_timezone="UTC")
    e_ist = ledger.ingest(res, default_timezone="Asia/Kolkata")
    assert e_utc[0].id != e_ist[0].id
    assert e_utc[0].timestamp != e_ist[0].timestamp
    assert len(ledger.all()) == 2


def test_change_candidates_sql_error_and_ignores_non_mutating_event(tmp_path):
    ledger, _ = _ingest_scenario(tmp_path, "sql_error_dev")
    evidence = ledger.all()
    timeline, untimed = build_timeline(evidence)
    assert all(len(ev.description) <= MAX_DESCRIPTION_LEN for ev in timeline)
    assert isinstance(untimed, list)

    fail_ts = datetime(2026, 12, 18, 6, 15, 13, tzinfo=timezone.utc)
    cands = change_candidates(timeline, evidence, fail_ts, timedelta(hours=1))
    assert cands
    assert cands[0].reason == "git_commit"
    assert "refactor: simplify join expression" in cands[0].event.description
    ev_by_id = {e.id: e for e in evidence}
    sha10 = str(ev_by_id[cands[0].event.evidence_ids[0]].metadata["sha"])[:10]
    assert sha10 in cands[0].event.description
    assert "refactor: simplify join expression" in ev_by_id[cands[0].event.evidence_ids[0]].content
    # Ensure older commit outside the 1-hour window is excluded.
    assert all(
        "initial" not in ev_by_id[c.event.evidence_ids[0]].content.lower()
        for c in cands
    )

    # Non-mutating JSON event must NOT be returned as a change candidate.
    non_mut = Evidence(
        id="E-NM",
        source="files",
        kind="json_record",
        content='{"event": "request_received"}',
        timestamp=datetime(2026, 12, 18, 6, 10, tzinfo=timezone.utc),
        metadata={"event": "request_received", "reference": "api.jsonl"},
    )
    tl_nm, _ = build_timeline([non_mut])
    assert change_candidates(tl_nm, [non_mut], fail_ts, timedelta(hours=1)) == []

    # Helper window queries.
    assert events_before(timeline, fail_ts, timedelta(minutes=30))
    assert events_between(timeline, fail_ts - timedelta(hours=1), fail_ts)


def test_overlapping_chunk_spans_caveat_and_description():
    chunk = Evidence(
        id="E-1",
        source="files",
        kind="log_chunk",
        content="2026-12-19T12:00:00Z INFO start\n2026-12-19T12:05:00Z INFO end",
        timestamp=datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc),
        metadata={
            "first_timestamp": "2026-12-19T12:00:00+00:00",
            "last_timestamp": "2026-12-19T12:05:00+00:00",
            "reference": "app.log [lines 1-50]",
        },
    )
    point = Evidence(
        id="E-2",
        source="files",
        kind="json_record",
        content='{"msg": "change"}',
        timestamp=datetime(2026, 12, 19, 12, 2, tzinfo=timezone.utc),
        metadata={"reference": "audit.json"},
    )
    untimed = Evidence(
        id="E-3",
        source="files",
        kind="text_chunk",
        content="no timestamp here",
        metadata={"reference": "notes.txt"},
    )
    tl, untimed_ids = build_timeline([chunk, point, untimed])
    assert untimed_ids == ["E-3"]
    assert "span=300s" in tl[0].description

    caveats = ordering_caveats([chunk, point])
    assert any("Overlapping time span" in c and "line-level search" in c for c in caveats)
