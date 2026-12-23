"""Report-only end-to-end investigation evaluation harness (test-only).

Runs every scenario in tests/expected through intake -> triage -> investigate,
and reports dev and held-out splits separately:
RETRIEVAL RECALL (required quotes in the ledger after investigation, independent
of the model), model calls, broker calls, wall time, loops, and supported hypothesis.

Usage:
    python -m tests.tools.investigation_report [--config config/llm.yaml] [--retrieval-only]
"""

from __future__ import annotations

import argparse
import tempfile
import time
from pathlib import Path
from typing import Any

from agent.cli_triage import _build_client_from_config, _load_config
from agent.context import build_triage_context
from agent.intake import run_intake
from agent.investigate import investigate
from agent.playbooks import load_playbooks
from agent.triage import TriageResult, triage
from graph.dependency import build_graph
from graph.timeline import build_timeline
from llm.client import GovernedClient
from llm.types import LLMError, ModelMessage, ModelRequest
from safety.masker import MaskSession
from tests.incident_factory.cli import generate_scenario
from tests.incident_factory.scenarios import SCENARIOS
from tests.scoring.expected_schema import ExpectedAnswer

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_EXPECTED_DIR = _REPO_ROOT / "tests" / "expected"


def _compute_retrieval_recall(ledger, exp: ExpectedAnswer) -> tuple[int, int, list[str]]:
    """Count required evidence quotes present in ``ledger`` and return missing quotes."""
    all_ev = ledger.all()
    hits = 0
    total = len(exp.required_evidence)
    found_quotes: list[str] = []
    for req in exp.required_evidence:
        hint_low = req.reference_hint.lower()
        found = any(
            hint_low in str(ev.metadata.get("reference", "")).lower()
            and ledger.contains_quote(ev.id, req.quote)
            for ev in all_ev
        )
        if found:
            hits += 1
            found_quotes.append(req.quote)
    return hits, total, found_quotes


def _run_split(
    label: str,
    scenario_ids: list[str],
    cfg: dict[str, Any],
    *,
    retrieval_only: bool = False,
) -> list[dict[str, Any]]:
    print(f"\n=== {label} ===")
    rows: list[dict[str, Any]] = []
    playbooks, _ = load_playbooks(_REPO_ROOT / "playbooks")
    token_budget = int(cfg.get("triage_context_token_budget", 5000))

    with tempfile.TemporaryDirectory() as tmp:
        tmp_root = Path(tmp)
        for sid in scenario_ids:
            exp = ExpectedAnswer.model_validate_json(
                (_EXPECTED_DIR / f"{sid}.json").read_text(encoding="utf-8")
            )
            bundle = generate_scenario(sid, output_dir=tmp_root / sid)
            session = MaskSession()

            t0 = time.monotonic()
            ledger, intake_report = run_intake(
                bundle,
                session,
                repo_root=_REPO_ROOT,
            )
            intake_hits, total_req, intake_found = _compute_retrieval_recall(ledger, exp)
            graph = build_graph(ledger.all())
            timeline, _ = build_timeline(ledger.all())

            if retrieval_only:
                gov = None
                triage_res = TriageResult(
                    is_real_incident=True,
                    real_vs_false_reason="retrieval-only run",
                    failure_domain="generic_fallback",
                    severity="unknown",
                    severity_justification="not available in evidence",
                    playbook_ids=("generic_fallback",),
                )
            else:
                client, gov_cfg = _build_client_from_config(cfg)
                gov = GovernedClient(client, session, config=gov_cfg)
                ctx = build_triage_context(
                    intake_report.signals,
                    ledger,
                    graph,
                    timeline,
                    intake_report,
                    token_budget=token_budget,
                )
                triage_res = triage(
                    intake_report.signals,
                    ctx,
                    playbooks,
                    gov,
                    ledger=ledger,
                    mask_session=session,
                    graph=graph,
                )

            inv_res = investigate(
                bundle,
                triage_res,
                intake_report,
                ledger,
                playbooks,
                gov,
                session,
                graph=graph,
                repo_root=_REPO_ROOT,
            )
            total_wall_s = time.monotonic() - t0
            hits, total_req, inv_found = _compute_retrieval_recall(ledger, exp)
            new_after_inv = [q for q in inv_found if q not in intake_found]

            # Point 3: 20x noise bundle (intake caps and deferrals active).
            from tests.tools.check_context import _add_deterministic_noise

            stress_bundle = generate_scenario(sid, output_dir=tmp_root / f"{sid}_stress")
            _add_deterministic_noise(stress_bundle, seed=42)
            s_session = MaskSession()
            s_ledger, s_intake = run_intake(stress_bundle, s_session, repo_root=_REPO_ROOT)
            s_graph = build_graph(s_ledger.all())
            s_triage = TriageResult(
                is_real_incident=True,
                real_vs_false_reason="stress retrieval-only run",
                failure_domain="generic_fallback",
                severity="unknown",
                severity_justification="not available in evidence",
                playbook_ids=("generic_fallback",),
            )
            investigate(
                stress_bundle,
                s_triage,
                s_intake,
                s_ledger,
                playbooks,
                None,
                s_session,
                graph=s_graph,
                repo_root=_REPO_ROOT,
            )
            stress_hits, _, _ = _compute_retrieval_recall(s_ledger, exp)

            # Point 4: constrained intake caps (per-file 2 KiB, total 16 KiB, git log limit 3).
            c_session = MaskSession()
            c_ledger, c_intake = run_intake(
                bundle,
                c_session,
                repo_root=_REPO_ROOT,
                max_file_bytes=2048,
                max_total_bytes=16384,
                git_log_limit=3,
            )
            c_intake_hits, _, c_intake_found = _compute_retrieval_recall(c_ledger, exp)
            c_graph = build_graph(c_ledger.all())
            c_triage = TriageResult(
                is_real_incident=True,
                real_vs_false_reason="constrained intake retrieval-only run",
                failure_domain="generic_fallback",
                severity="unknown",
                severity_justification="not available in evidence",
                playbook_ids=("generic_fallback",),
            )
            investigate(
                bundle,
                c_triage,
                c_intake,
                c_ledger,
                playbooks,
                None,
                c_session,
                graph=c_graph,
                repo_root=_REPO_ROOT,
            )
            c_inv_hits, _, c_inv_found = _compute_retrieval_recall(c_ledger, exp)
            c_new_after_inv = [q for q in c_inv_found if q not in c_intake_found]

            total_model_calls = gov.usage.calls if gov is not None else 0
            row = {
                "scenario": sid,
                "intake_hits": intake_hits,
                "recall_hits": hits,
                "stress_hits": stress_hits,
                "c_intake_hits": c_intake_hits,
                "c_inv_hits": c_inv_hits,
                "c_new_after_inv": c_new_after_inv,
                "recall_total": total_req,
                "new_after_inv": new_after_inv,
                "status": inv_res.status,
                "model_calls_total": total_model_calls,
                "model_calls_inv": inv_res.model_calls,
                "broker_intake": inv_res.intake_broker_calls,
                "broker_inv": inv_res.investigation_broker_calls,
                "wall_s": round(total_wall_s, 3),
                "loops": len(inv_res.loops),
                "supported_hypothesis": inv_res.supported_hypothesis_id or "-",
            }
            rows.append(row)
            print(
                f"  {sid:<22} intake={intake_hits}/{total_req} inv={hits}/{total_req} "
                f"stress20x={stress_hits}/{total_req} "
                f"constrained={c_intake_hits}->{c_inv_hits}/{total_req} "
                f"model={total_model_calls:<2} broker={inv_res.intake_broker_calls}+{inv_res.investigation_broker_calls:<3} "
                f"wall={total_wall_s:.2f}s loops={len(inv_res.loops)} sup={row['supported_hypothesis']}"
            )
            if new_after_inv:
                print(f"    added_by_investigation: {new_after_inv}")
            if c_new_after_inv:
                print(f"    constrained_added_by_investigation: {c_new_after_inv}")

    sum_in = sum(r["intake_hits"] for r in rows)
    sum_hits = sum(r["recall_hits"] for r in rows)
    sum_st = sum(r["stress_hits"] for r in rows)
    sum_cin = sum(r["c_intake_hits"] for r in rows)
    sum_cinv = sum(r["c_inv_hits"] for r in rows)
    sum_req = sum(r["recall_total"] for r in rows)
    sum_model = sum(r["model_calls_total"] for r in rows)
    sum_broker = sum(r["broker_intake"] + r["broker_inv"] for r in rows)
    sum_wall = sum(r["wall_s"] for r in rows)
    sum_loops = sum(r["loops"] for r in rows)
    sup_cnt = sum(1 for r in rows if r["supported_hypothesis"] != "-")
    print(
        f"  Summary ({label}): intake={sum_in}/{sum_req} inv={sum_hits}/{sum_req} "
        f"stress20x={sum_st}/{sum_req} constrained={sum_cin}->{sum_cinv}/{sum_req} "
        f"model_calls={sum_model} broker_calls={sum_broker} "
        f"wall={sum_wall:.2f}s loops={sum_loops} supported={sup_cnt}/{len(rows)}"
    )
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run report-only investigation evaluation.")
    parser.add_argument("--config", type=Path, default=Path("config/llm.yaml"))
    parser.add_argument(
        "--retrieval-only",
        action="store_true",
        help="Skip model calls and report retrieval recall, broker calls, and wall time.",
    )
    args = parser.parse_args(argv)

    cfg = _load_config(args.config)
    if not args.retrieval_only:
        try:
            warmup_client, warmup_gov_cfg = _build_client_from_config(cfg)
            GovernedClient(warmup_client, MaskSession(), config=warmup_gov_cfg).complete(
                ModelRequest(
                    system="Respond with JSON.",
                    messages=[ModelMessage(role="user", content='{"ok": true}')],
                    max_output_tokens=16,
                    purpose="warmup",
                )
            )
            cold_load_s = float(getattr(warmup_client, "last_load_duration_s", 0.0))
            print(f"Warm-up cold-start load_duration_s: {cold_load_s:.3f}s")
        except LLMError as exc:
            print(f"ERROR: Model unreachable for warm-up: {exc}")
            return 1

    all_ids = sorted(p.stem for p in _EXPECTED_DIR.glob("*.json") if p.stem in SCENARIOS)
    dev_ids = [sid for sid in all_ids if SCENARIOS[sid].split == "dev"]
    held_ids = [sid for sid in all_ids if SCENARIOS[sid].split != "dev"]

    _run_split("dev", dev_ids, cfg, retrieval_only=args.retrieval_only)
    _run_split("held-out", held_ids, cfg, retrieval_only=args.retrieval_only)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
