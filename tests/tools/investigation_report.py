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


def _compute_retrieval_recall(ledger, exp: ExpectedAnswer) -> tuple[int, int]:
    """Count required evidence quotes present in ``ledger`` (model-independent)."""
    all_ev = ledger.all()
    hits = 0
    total = len(exp.required_evidence)
    for req in exp.required_evidence:
        hint_low = req.reference_hint.lower()
        found = any(
            hint_low in str(ev.metadata.get("reference", "")).lower()
            and ledger.contains_quote(ev.id, req.quote)
            for ev in all_ev
        )
        if found:
            hits += 1
    return hits, total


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
            hits, total_req = _compute_retrieval_recall(ledger, exp)

            total_model_calls = gov.usage.calls if gov is not None else 0
            row = {
                "scenario": sid,
                "recall_hits": hits,
                "recall_total": total_req,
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
            recall_str = f"{hits}/{total_req}"
            broker_str = f"{inv_res.intake_broker_calls}+{inv_res.investigation_broker_calls}"
            print(
                f"  {sid:<22} recall={recall_str:<5} status={inv_res.status:<8} "
                f"model_calls={total_model_calls:<2} (inv={inv_res.model_calls}) "
                f"broker={broker_str:<7} wall={total_wall_s:.2f}s "
                f"loops={len(inv_res.loops)} supported={row['supported_hypothesis']}"
            )

    sum_hits = sum(r["recall_hits"] for r in rows)
    sum_req = sum(r["recall_total"] for r in rows)
    pct = (100.0 * sum_hits / sum_req) if sum_req else 100.0
    sum_model = sum(r["model_calls_total"] for r in rows)
    sum_broker = sum(r["broker_intake"] + r["broker_inv"] for r in rows)
    sum_wall = sum(r["wall_s"] for r in rows)
    sum_loops = sum(r["loops"] for r in rows)
    sup_cnt = sum(1 for r in rows if r["supported_hypothesis"] != "-")
    print(
        f"  Summary ({label}): RETRIEVAL_RECALL={sum_hits}/{sum_req} ({pct:.1f}%) "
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
