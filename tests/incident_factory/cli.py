"""CLI to generate deterministic synthetic incident bundles into outputs/incidents/."""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path

from tests.incident_factory.scenarios import SCENARIOS


def generate_scenario(
    scenario_id: str,
    *,
    output_dir: Path | None = None,
    seed: int | None = None,
    variant: str | None = None,
) -> Path:
    spec = SCENARIOS[scenario_id]
    target = (
        output_dir
        if output_dir is not None
        else Path("outputs") / "incidents" / scenario_id
    )
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True, exist_ok=True)
    spec.builder(
        target,
        spec.default_seed if seed is None else seed,
        spec.default_variant if variant is None else variant,
    )
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate synthetic incident bundles.")
    parser.add_argument(
        "scenario",
        nargs="?",
        default="all",
        help="Scenario ID or 'all'.",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Output base directory (default: outputs/incidents).",
    )
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--variant", type=str, default=None)
    args = parser.parse_args(argv)

    ids = sorted(SCENARIOS) if args.scenario == "all" else [args.scenario]
    for sid in ids:
        base = (args.out / sid) if args.out is not None else None
        out_path = generate_scenario(sid, output_dir=base, seed=args.seed, variant=args.variant)
        print(f"generated {sid} -> {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
