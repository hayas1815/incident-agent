"""Report-only context coverage checker for triage context building (test-only).

Usage:
    python -m tests.tools.check_context
"""

from __future__ import annotations

import argparse
import random
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from agent.context import DEFAULT_TOKEN_BUDGET, build_triage_context
from agent.intake import run_intake
from graph.dependency import build_graph
from graph.timeline import build_timeline
from llm.types import estimate_tokens
from safety.masker import MaskSession
from tests.incident_factory.cli import generate_scenario
from tests.incident_factory.scenarios import SCENARIOS
from tests.scoring.expected_schema import ExpectedAnswer

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_EXPECTED_DIR = _REPO_ROOT / "tests" / "expected"


def _fixed_clock() -> datetime:
    return datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)


def _norm_ws(text: str) -> str:
    return " ".join(text.split()).lower()


def _add_deterministic_noise(bundle: Path, seed: int = 42) -> None:
    """Append ~20x volume of generic unrelated logs and configs (deterministic)."""
    rng = random.Random(seed)
    orig_bytes = sum(
        p.stat().st_size for p in bundle.rglob("*") if p.is_file() and ".git" not in p.parts
    )
    target_bytes = max(orig_bytes * 20, 40_000)
    added = 0
    log_dir = bundle / "logs"
    cfg_dir = bundle / "configs"
    log_dir.mkdir(parents=True, exist_ok=True)
    cfg_dir.mkdir(parents=True, exist_ok=True)

    idx = 0
    while added < target_bytes:
        idx += 1
        if idx % 3 == 0:
            content = (
                f"service: bg_worker_{idx}\n"
                f"retries: {rng.randint(1, 5)}\n"
                f"poll_interval_ms: {rng.randint(100, 900)}\n"
                + "\n".join(f"param_{j}: val_{rng.randint(1000, 9999)}" for j in range(15))
                + "\n"
            )
            dest = cfg_dir / f"noise_{idx:03d}.yaml"
        else:
            lines = []
            for j in range(25):
                lvl = "WARN" if rng.random() < 0.2 else "INFO"
                lines.append(
                    f"2026-12-18T00:{j % 60:02d}:{idx % 60:02d}Z {lvl} "
                    f"bg_worker_{idx} heartbeat ok seq={rng.randint(1000, 9999)}"
                )
            content = "\n".join(lines) + "\n"
            dest = log_dir / f"noise_{idx:03d}.log"
        dest.write_text(content, encoding="utf-8")
        added += len(content.encode("utf-8"))


def _section_tokens(prompt_body: str) -> dict[str, int]:
    markers = ("## SIGNALS", "## FACTS", "## EVIDENCE DIGEST", "## FULL EVIDENCE")
    positions: list[tuple[str, int]] = []
    for m in markers:
        idx = prompt_body.find(m)
        if idx != -1:
            positions.append((m, idx))
    positions.sort(key=lambda kv: kv[1])

    out: dict[str, int] = {}
    if positions:
        out["notice"] = estimate_tokens(prompt_body[: positions[0][1]])
    for i, (m, pos) in enumerate(positions):
        end = positions[i + 1][1] if i + 1 < len(positions) else len(prompt_body)
        key = m.replace("## ", "").lower().replace(" ", "_")
        out[key] = estimate_tokens(prompt_body[pos:end])
    return out


def _check_split(
    label: str,
    scenario_ids: list[str],
    *,
    token_budget: int,
    stress: bool = False,
) -> None:
    mode_tag = " [STRESS 20x]" if stress else ""
    print(f"\n=== {label}{mode_tag} (token_budget={token_budget}) ===")
    total_quotes = 0
    full_hits = 0
    digest_hits = 0
    absent_hits = 0

    with tempfile.TemporaryDirectory() as tmp:
        tmp_root = Path(tmp)
        for sid in scenario_ids:
            exp = ExpectedAnswer.model_validate_json(
                (_EXPECTED_DIR / f"{sid}.json").read_text(encoding="utf-8")
            )
            bundle = generate_scenario(sid, output_dir=tmp_root / sid)
            if stress:
                _add_deterministic_noise(bundle, seed=42)
            ledger, report = run_intake(
                bundle,
                MaskSession(),
                repo_root=_REPO_ROOT,
                clock=_fixed_clock,
            )
            graph = build_graph(ledger.all())
            timeline, _ = build_timeline(ledger.all())
            ctx = build_triage_context(
                report.signals,
                ledger,
                graph,
                timeline,
                report,
                token_budget=token_budget,
            )
            full_set = set(ctx.full_text_evidence_ids)
            digest_set = set(ctx.digest_evidence_ids)
            sec = _section_tokens(ctx.prompt_body)
            print(
                f"\n  {sid}: ingested={len(ledger.all())} deferred={len(report.deferred)} "
                f"digest_lines={len(ctx.digest_evidence_ids)} tokens={ctx.estimated_tokens} "
                f"(notice={sec.get('notice',0)} sig={sec.get('signals',0)} "
                f"facts={sec.get('facts',0)} digest={sec.get('evidence_digest',0)} "
                f"full={sec.get('full_evidence',0)})"
            )
            for req in exp.required_evidence:
                total_quotes += 1
                q_norm = _norm_ws(req.quote)
                status = "absent"
                for ev in ledger.all():
                    if q_norm in _norm_ws(ev.content):
                        if ev.id in full_set:
                            status = "full_text"
                            break
                        if ev.id in digest_set:
                            status = "digest_only"
                if status == "full_text":
                    full_hits += 1
                elif status == "digest_only":
                    digest_hits += 1
                else:
                    absent_hits += 1
                print(f"    [{status}] {req.reference_hint}: {req.quote!r}")

    print(
        f"\n  Summary ({label}): total_quotes={total_quotes} "
        f"full_text={full_hits} digest_only={digest_hits} absent={absent_hits}"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Report triage context coverage across scenarios.")
    parser.add_argument("--token-budget", type=int, default=DEFAULT_TOKEN_BUDGET)
    parser.add_argument(
        "--stress",
        action="store_true",
        help="Add 20x deterministic noise and report budgets 3000 and 6000.",
    )
    args = parser.parse_args(argv)

    all_ids = sorted(p.stem for p in _EXPECTED_DIR.glob("*.json") if p.stem in SCENARIOS)
    dev_ids = [sid for sid in all_ids if SCENARIOS[sid].split == "dev"]
    held_ids = [sid for sid in all_ids if SCENARIOS[sid].split != "dev"]

    budgets = (2000, 3000, 6000) if args.stress else (args.token_budget,)
    for budget in budgets:
        _check_split("dev", dev_ids, token_budget=budget, stress=args.stress)
        _check_split("held-out", held_ids, token_budget=budget, stress=args.stress)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
