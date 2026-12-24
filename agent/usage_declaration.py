"""Generate docs/USAGE_DECLARATION.md from completed run directories (Step 10d).

Reads ``<runs_dir>/*/usage.json`` and ``<runs_dir>/*/package.json`` and writes
a deterministic Markdown usage declaration covering model metadata, prompt
hashes, tokens, model/broker calls by phase, wall clock, and external services.

Usage:
    python -m agent.usage_declaration <runs_dir> [--out docs/USAGE_DECLARATION.md]
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def generate_usage_declaration(runs_dir: Path) -> str:
    """Build Markdown usage declaration from all run subdirectories under ``runs_dir``."""
    run_dirs = sorted(
        p for p in runs_dir.iterdir()
        if p.is_dir() and (p / "usage.json").is_file()
    ) if runs_dir.is_dir() else []

    rows: list[dict[str, Any]] = []
    models: set[str] = set()
    versions: set[str] = set()
    seeds: set[str] = set()
    temps: set[str] = set()
    prompt_hashes: set[str] = set()
    egress_hosts: set[str] = set()
    egress_enabled_any = False
    hardware_vals: set[str] = set()
    memory_vals: set[str] = set()

    tot_in = 0
    tot_out = 0
    tot_model = 0
    tot_intake = 0
    tot_inv = 0
    tot_tools = 0
    tot_wall = 0.0

    for rdir in run_dirs:
        usage = json.loads((rdir / "usage.json").read_text(encoding="utf-8"))
        pkg_path = rdir / "package.json"
        inc_id = rdir.name
        if pkg_path.is_file():
            pkg = json.loads(pkg_path.read_text(encoding="utf-8"))
            inc_id = str(pkg.get("incident", {}).get("id") or rdir.name)

        cfg = usage.get("config") or {}
        if usage.get("model"):
            models.add(str(usage["model"]))
        if usage.get("version"):
            versions.add(str(usage["version"]))
        if usage.get("seed") is not None:
            seeds.add(str(usage["seed"]))
        temp_val = cfg.get("temperature", 0.0)
        temps.add(str(temp_val))
        hardware_vals.add(str(cfg.get("hardware") or "not specified"))
        memory_vals.add(str(cfg.get("peak_model_memory") or "not measured"))
        for ph in usage.get("prompt_hashes") or []:
            prompt_hashes.add(str(ph))

        if cfg.get("egress_enabled"):
            egress_enabled_any = True
            for h in cfg.get("allowed_hosts") or []:
                egress_hosts.add(str(h))

        in_tok = int(usage.get("input_tokens") or 0)
        out_tok = int(usage.get("output_tokens") or 0)
        m_calls = int(cfg.get("model_calls") or 0)
        b_intake = int(cfg.get("intake_broker_calls") or 0)
        b_inv = int(cfg.get("investigation_broker_calls") or 0)
        t_calls = int(usage.get("tool_calls") or (b_intake + b_inv))
        wall_s = float(usage.get("wall_clock_seconds") or 0.0)

        tot_in += in_tok
        tot_out += out_tok
        tot_model += m_calls
        tot_intake += b_intake
        tot_inv += b_inv
        tot_tools += t_calls
        tot_wall += wall_s

        rows.append(
            {
                "incident": inc_id,
                "in_tok": in_tok,
                "out_tok": out_tok,
                "model_calls": m_calls,
                "intake_calls": b_intake,
                "inv_calls": b_inv,
                "tool_calls": t_calls,
                "wall_s": wall_s,
            }
        )

    lines = [
        "# Usage Declaration",
        "",
        "## Model & Configuration",
        f"- **Model name:** {', '.join(sorted(models)) or 'none'}",
        f"- **Model version / digest:** {', '.join(sorted(versions)) or 'none'}",
        f"- **Temperature:** {', '.join(sorted(temps)) or '0.0'}",
        f"- **Seed:** {', '.join(sorted(seeds)) or 'none'}",
        f"- **Hardware:** {', '.join(sorted(hardware_vals)) or 'not specified'}",
        f"- **Peak model memory:** {', '.join(sorted(memory_vals)) or 'not measured'}",
        f"- **Prompt template hashes:** {', '.join(f'`{h}`' for h in sorted(prompt_hashes)) or 'none'}",
        "",
        "## External Services",
    ]
    if egress_enabled_any:
        hosts = ", ".join(sorted(egress_hosts)) or "(unspecified)"
        lines.append(f"- Egress was enabled for: {hosts}")
    else:
        lines.append("- **None** (egress was disabled for all runs; local/offline execution only).")

    lines.extend(
        [
            "",
            "## Totals",
            f"- **Incidents:** {len(rows)}",
            f"- **Input tokens:** {tot_in}",
            f"- **Output tokens:** {tot_out}",
            f"- **Model calls:** {tot_model}",
            f"- **Broker (tool) calls — intake:** {tot_intake}",
            f"- **Broker (tool) calls — investigation:** {tot_inv}",
            f"- **Broker (tool) calls — total:** {tot_tools}",
            f"- **Wall clock total (s):** {tot_wall:.3f}",
            "",
            "## Per-Incident Breakdown",
            "",
            "| Incident | Input Tokens | Output Tokens | Model Calls | Intake Calls | Investigation Calls | Total Tool Calls | Wall Clock (s) |",
            "|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for r in rows:
        lines.append(
            f"| `{r['incident']}` | {r['in_tok']} | {r['out_tok']} | {r['model_calls']} "
            f"| {r['intake_calls']} | {r['inv_calls']} | {r['tool_calls']} | {r['wall_s']:.3f} |"
        )
    lines.extend(
        [
            "",
            "## Measurement Methodology",
            "- **Wall-clock time:** measured with `time.monotonic()` across the full incident pipeline (`intake` through `diagnose`).",
            "- **Input/output tokens:** reported by the model server API when provided; otherwise conservative local estimate `ceil(max(len(text), len(utf8_bytes)) / 3)`.",
            "- **Model calls:** counted by `GovernedClient` across triage, hypothesis evaluation, and diagnosis.",
            "- **Broker (tool) calls:** counted separately by the intake and investigation `ReadOnlyBroker` audit logs.",
            "- **Peak model memory:** read from the local server API when available (e.g., `ollama ps`), otherwise recorded as `not measured`.",
            "- **Hardware:** read from the `hardware` field in `config/llm.yaml`.",
            "- **External services:** `none` unless `egress_enabled: true` is configured with explicit `allowed_hosts`.",
            "",
        ]
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate docs/USAGE_DECLARATION.md from runs.")
    parser.add_argument("runs_dir", type=Path, help="Directory containing per-incident run folders")
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("docs/USAGE_DECLARATION.md"),
        help="Output Markdown path",
    )
    args = parser.parse_args(argv)

    md = generate_usage_declaration(args.runs_dir)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(md, encoding="utf-8")
    print(f"Wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
