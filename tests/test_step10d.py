"""Tests for Step 10d: git diff change-pair claims, wording guard, and usage declaration."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from agent.diagnose import (
    _extract_git_change_pair_claim,
    _validate_or_build_root_cause_wording,
)
from agent.ledger import EvidenceLedger
from agent.schemas import Claim
from agent.usage_declaration import main as usage_main
from broker.sources import RetrievalResult
from safety.masker import MaskSession

_T0 = datetime(2026, 12, 18, 5, 50, 0, tzinfo=timezone.utc)


def test_10d_extract_git_change_pair_claim_verbatim() -> None:
    session = MaskSession()
    ledger = EvidenceLedger(session, clock=lambda: _T0)
    diff_text = (
        "commit 1068460f4ce827abe8a51f7608a7a7a6830f2168\n"
        "Author: Bot <bot@example.iam.gserviceaccount.com>\n"
        "Date:   Fri Dec 18 05:50:00 2026 +0000\n\n"
        "    refactor: simplify join expression\n\n"
        "diff --git a/sql/orders_stage.sql b/sql/orders_stage.sql\n"
        "index 1111111..2222222 100644\n"
        "--- a/sql/orders_stage.sql\n"
        "+++ b/sql/orders_stage.sql\n"
        "@@ -1,3 +1,3 @@\n"
        " SELECT o.order_id, c.region\n"
        "-JOIN dim_customers c ON CAST(o.customer_id AS STRING) = c.customer_code\n"
        "+JOIN dim_customers c ON o.customer_id = c.customer_code\n"
    )
    stored = ledger.ingest(
        RetrievalResult(
            source_name="git",
            reference="git:show:1068460f4c",
            content=diff_text,
            truncated=False,
            retrieved_at=_T0,
        )
    )
    ev = stored[0]
    claim, sha, path = _extract_git_change_pair_claim(
        ev,
        ledger,
        ledger.all(),
        component="orders_stage",
        mask_session=session,
        claim_id="C1",
    )
    assert claim is not None
    assert sha == "1068460f4c"
    assert path == "sql/orders_stage.sql"
    assert claim.statement.startswith("Commit 1068460f4c changed sql/orders_stage.sql: removed ")
    assert " / added " in claim.statement
    assert claim.quote is not None
    assert ledger.contains_quote(ev.id, claim.quote)


def test_10d_wording_guard_rejects_template_invented_and_weak_overlap() -> None:
    session = MaskSession()
    claims = [
        Claim(
            id="C1",
            statement="Commit 1068460f4c changed sql/orders_stage.sql: removed CAST",
            evidence_ids=["E-001"],
            quote="-JOIN dim_customers c ON CAST(o.customer_id AS STRING) = c.customer_code",
        ),
        Claim(
            id="C2",
            statement="Corroborating json_record evidence (E-002): signature mismatch",
            evidence_ids=["E-002"],
            quote="No matching signature for operator = for argument types: INT64, STRING",
        ),
    ]
    ledger_low = "orders_stage dim_customers customer_id customer_code int64 string"

    # Generic template rejected -> code fallback.
    rc_tmpl = _validate_or_build_root_cause_wording(
        "A recent edit modified a join, cast, filter, or expression in orders_stage",
        verified_claims=claims,
        ledger_text_low=ledger_low,
        component="orders_stage",
        change_sha="1068460f4c",
        change_path="sql/orders_stage.sql",
        mask_session=session,
    )
    assert rc_tmpl is not None
    assert rc_tmpl.startswith("Component orders_stage failed with ")
    assert "preceded by commit 1068460f4c that changed sql/orders_stage.sql" in rc_tmpl

    # Invented snake_case identifier absent from ledger rejected -> code fallback.
    rc_inv = _validate_or_build_root_cause_wording(
        "dim_customers join in bogus_missing_table failed with INT64 STRING mismatch",
        verified_claims=claims,
        ledger_text_low=ledger_low,
        component="orders_stage",
        change_sha="1068460f4c",
        change_path="sql/orders_stage.sql",
        mask_session=session,
    )
    assert rc_inv is not None
    assert "bogus_missing_table" not in rc_inv

    # Valid rewording sharing >=2 distinctive tokens and no invented identifiers accepted.
    good_text = "Removed CAST on customer_id in dim_customers join causing INT64 STRING error"
    rc_good = _validate_or_build_root_cause_wording(
        good_text,
        verified_claims=claims,
        ledger_text_low=ledger_low,
        component="orders_stage",
        change_sha="1068460f4c",
        change_path="sql/orders_stage.sql",
        mask_session=session,
    )
    assert rc_good == good_text


def test_10d_usage_declaration_generator(tmp_path: Path) -> None:
    runs_dir = tmp_path / "runs"
    for name, in_t, out_t, m_c, i_c, inv_c, wall in [
        ("inc_a", 1000, 200, 4, 15, 5, 12.5),
        ("inc_b", 500, 100, 2, 10, 3, 6.25),
    ]:
        rdir = runs_dir / name
        rdir.mkdir(parents=True)
        (rdir / "package.json").write_text(
            json.dumps({"incident": {"id": name}}),
            encoding="utf-8",
        )
        (rdir / "usage.json").write_text(
            json.dumps(
                {
                    "model": "qwen3.5:4b",
                    "version": "sha256:deadbeef",
                    "prompt_hashes": ["hash1", "hash2"],
                    "seed": 0,
                    "config": {
                        "temperature": 0.0,
                        "model_calls": m_c,
                        "intake_broker_calls": i_c,
                        "investigation_broker_calls": inv_c,
                        "egress_enabled": False,
                    },
                    "input_tokens": in_t,
                    "output_tokens": out_t,
                    "tool_calls": i_c + inv_c,
                    "wall_clock_seconds": wall,
                }
            ),
            encoding="utf-8",
        )

    out_md = tmp_path / "USAGE_DECLARATION.md"
    rc = usage_main([str(runs_dir), "--out", str(out_md)])
    assert rc == 0
    text = out_md.read_text(encoding="utf-8")
    assert "qwen3.5:4b" in text
    assert "sha256:deadbeef" in text
    assert "hash1" in text
    assert "**Input tokens:** 1500" in text
    assert "**Output tokens:** 300" in text
    assert "**Model calls:** 6" in text
    assert "**Broker (tool) calls — intake:** 25" in text
    assert "**Broker (tool) calls — investigation:** 8" in text
    assert "**None**" in text
    assert "inc_a" in text and "inc_b" in text
