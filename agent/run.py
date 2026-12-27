"""Full Level 1 incident-agent CLI runner (Step 10b).

Usage:
    python -m agent.run <bundle_dir> [--config config/llm.yaml]
        [--record FILE | --replay FILE] [--out-dir outputs/runs/<name>]

Enforces a 900-second wall-clock budget, prints per-stage timing, and writes:
- package.json
- trace.json
- usage.json
- reasoning.md

All evidence and model text fields are treated as untrusted data (nothing is
marked safe for downstream HTML rendering).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from pathlib import Path
from typing import Any

from agent.bundle_guard import BundleSafetyError, check_bundle_root
from agent.cli_triage import _build_client_from_config, _load_config
from agent.context import build_triage_context
from agent.diagnose import DiagnosisBundle, diagnose
from agent.intake import run_intake
from agent.ledger import verify_ledger_integrity
from agent.investigate import InvestigationResult, investigate
from agent.package import build_package
from agent.playbooks import load_playbooks
from agent.schemas import Package
from agent.triage import TriageResult, triage
from graph.dependency import build_graph
from graph.timeline import build_timeline
from llm.client import GovernedClient
from llm.types import LLMBudget, LLMError
from render.html import render_package_html
from safety.masker import MaskSession

DEFAULT_WALL_CLOCK_BUDGET_S = 900.0
_REPO_ROOT = Path(__file__).resolve().parent.parent


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _canonical_json(payload: Any) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def _bundle_evidence_digest(evidence: Any) -> str:
    items = []
    for ev in evidence:
        meta = {
            k: v
            for k, v in ev.metadata.items()
            if k != "provenance"
        }
        items.append(
            {
                "id": ev.id,
                "source": ev.source,
                "kind": ev.kind,
                "content": ev.content,
                "metadata": meta,
            }
        )
    return _sha256_text(_canonical_json(items))


def _prompt_template_hashes(repo_root: Path) -> dict[str, str]:
    prompt_dir = repo_root / "llm" / "prompts"
    out: dict[str, str] = {}
    if prompt_dir.is_dir():
        for path in sorted(prompt_dir.glob("*.txt")):
            out[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def build_replay_manifest(
    bundle_id: str,
    cfg: dict[str, Any],
    ledger: Any,
    repo_root: Path,
) -> dict[str, Any]:
    """Build the deterministic conditions manifest used to bind a replay file."""
    config_payload = {
        k: v for k, v in cfg.items()
    }
    return {
        "manifest_version": "1",
        "bundle_id": bundle_id,
        "provider": cfg.get("provider"),
        "model": cfg.get("model"),
        "seed": cfg.get("seed", 0),
        "temperature": float(cfg.get("temperature", 0.0)),
        "bundle_evidence_sha256": _bundle_evidence_digest(ledger.all()),
        "config_sha256": _sha256_text(_canonical_json(config_payload)),
        "prompt_template_hashes": _prompt_template_hashes(repo_root),
    }


def deterministic_package_payload(pkg: Package) -> dict[str, Any]:
    """Return package JSON without wall-clock/timing fields for replay comparison."""
    data = pkg.model_dump(mode="json")
    usage = data.get("usage") or {}
    usage.pop("wall_clock_seconds", None)
    cfg = usage.get("config") or {}
    cfg.pop("stage_times_seconds", None)
    for ev in (data.get("investigation") or {}).get("evidence") or []:
        prov = (ev.get("metadata") or {}).get("provenance")
        if isinstance(prov, dict):
            prov.pop("retrieved_at", None)
    return data


def _diff_payload_paths(
    expected: Any,
    actual: Any,
    *,
    prefix: str = "",
    limit: int = 50,
) -> list[str]:
    """Return deterministic JSON paths where two payloads differ (bounded)."""
    diffs: list[str] = []

    def _walk(left: Any, right: Any, path: str) -> None:
        if len(diffs) >= limit:
            return
        if type(left) is not type(right):
            diffs.append(path or "<root>")
            return
        if isinstance(left, dict) and isinstance(right, dict):
            for key in sorted(set(left) | set(right)):
                if len(diffs) >= limit:
                    return
                child = f"{path}.{key}" if path else str(key)
                if key not in left or key not in right:
                    diffs.append(child)
                else:
                    _walk(left[key], right[key], child)
            return
        if isinstance(left, list) and isinstance(right, list):
            if len(left) != len(right):
                diffs.append(f"{path or '<root>'}.length")
                return
            for idx, (l_item, r_item) in enumerate(zip(left, right)):
                if len(diffs) >= limit:
                    return
                _walk(l_item, r_item, f"{path}[{idx}]")
            return
        if left != right:
            diffs.append(path or "<root>")

    _walk(expected, actual, prefix)
    return diffs


def verify_replay(
    bundle_dir: str | Path,
    cfg: dict[str, Any],
    replay_path: Path,
    *,
    expected_payload: dict[str, Any] | None = None,
    repo_root: Path = _REPO_ROOT,
    wall_clock_budget_s: float = DEFAULT_WALL_CLOCK_BUDGET_S,
    allow_manifest_mismatch: bool = False,
) -> dict[str, Any]:
    """Execute a recorded replay and optionally compare deterministic package payloads."""
    pkg, _inv_res, _diag_bundle, _stage_times = run_pipeline(
        bundle_dir,
        cfg,
        repo_root=repo_root,
        replay_path=replay_path,
        wall_clock_budget_s=wall_clock_budget_s,
        allow_manifest_mismatch=allow_manifest_mismatch,
    )
    actual = deterministic_package_payload(pkg)
    actual_sha = _sha256_text(_canonical_json(actual))
    mismatches: list[str] = []
    matches_expected: bool | None = None
    if expected_payload is not None:
        mismatches = _diff_payload_paths(expected_payload, actual)
        matches_expected = not mismatches
    return {
        "replay_check_version": "1",
        "schema_ok": True,
        "matches_expected": matches_expected,
        "mismatch_paths": mismatches,
        "deterministic_package_sha256": actual_sha,
        "evidence_count": len(pkg.investigation.evidence),
        "classification": (
            pkg.diagnosis.causal_assessment.classification
            if pkg.diagnosis.causal_assessment is not None
            else None
        ),
    }


def _format_reasoning_md(
    pkg: Package,
    triage_res: TriageResult,
    inv_res: InvestigationResult,
    diag_bundle: DiagnosisBundle,
    stage_times: dict[str, float],
) -> str:
    """Render plain-text/markdown reasoning summary without marking content safe."""
    flagged_ids = {f.evidence_id for f in pkg.security.injection_flags}
    lines = [
        f"# Incident Report: {pkg.incident.id}",
        "",
        f"- **Is real incident**: `{pkg.incident.is_real_incident}`",
        f"- **Failure domain**: `{pkg.incident.failure_domain}`",
        f"- **Severity**: `{pkg.incident.severity}`",
        f"- **First affected component**: `{pkg.incident.first_affected_component or 'unknown'}`",
        f"- **Confidence**: `{pkg.diagnosis.confidence.level}` ({pkg.diagnosis.confidence.score:.2f})",
        f"- **Approval gate**: `{pkg.approval_gate.decision}`",
        "",
        "## Initial abnormal signal",
    ]
    if pkg.incident.signals:
        for sig in pkg.incident.signals:
            ts = sig.timestamp.isoformat() if sig.timestamp else "none"
            fl = " [flagged]" if sig.id in flagged_ids else ""
            lines.append(f"- **{sig.id}** ({sig.source}, {ts}){fl}: {sig.summary}")
    else:
        lines.append("- (none)")

    lines.extend(["", "## Affected components"])
    dep = pkg.investigation.dependency_trace
    lines.append(
        f"- **First affected component**: `{pkg.incident.first_affected_component or 'not available in evidence'}`"
    )
    if dep.upstream or dep.downstream:
        lines.append(f"- **Upstream chain**: {', '.join(dep.upstream) if dep.upstream else '(none)'}")
        lines.append(f"- **Downstream blast radius**: {', '.join(dep.downstream) if dep.downstream else '(none)'}")
    else:
        lines.append("- **Dependency graph**: not available in evidence")

    by_src = pkg.usage.config.get("tool_calls_by_source") or {}
    src_str = ", ".join(f"{k}={v}" for k, v in by_src.items()) or "n/a"
    hyp_open = sum(1 for h in pkg.investigation.hypotheses if h.status == "open")
    hyp_closed = sum(1 for h in pkg.investigation.hypotheses if h.status in ("supported", "rejected"))
    lines.extend(
        [
            "",
            "## Investigation activities",
            f"- **Tool calls**: {pkg.usage.tool_calls} ({src_str})",
            f"- **Model calls**: {pkg.usage.config.get('model_calls', 0)}",
            f"- **Loops**: {len(pkg.investigation.loops)}",
            f"- **Hypotheses**: {hyp_open} open / {hyp_closed} closed (total {len(pkg.investigation.hypotheses)})",
            "",
            "## Diagnosis",
            f"- **Symptom**: {pkg.diagnosis.symptom}",
            f"- **Root cause**: {pkg.diagnosis.root_cause or 'None (not verified)'}",
            f"- **Summary**: {pkg.diagnosis.summary}",
            f"- **Confidence rationale**: {pkg.diagnosis.confidence.rationale}",
            "",
            "## Verified Claims",
        ]
    )
    if pkg.diagnosis.claims:
        for c in pkg.diagnosis.claims:
            q = f' | quote: "{c.quote}"' if c.quote else ""
            lines.append(f"- **{c.id}** ({', '.join(c.evidence_ids)}): {c.statement}{q}")
    else:
        lines.append("- (none)")

    lines.extend(["", "## Missing Evidence"])
    if pkg.diagnosis.missing_evidence:
        for item in pkg.diagnosis.missing_evidence:
            lines.append(f"- {item}")
    else:
        lines.append("- (none)")

    lines.extend(["", "## Verification Notes"])
    if diag_bundle.verification.removed_claims:
        for c in diag_bundle.verification.removed_claims:
            lines.append(f"- Removed claim `{c.id}`")
    if diag_bundle.verification.ordering_risks:
        for r in diag_bundle.verification.ordering_risks:
            lines.append(f"- Ordering risk: {r}")
    if triage_res.notes:
        for n in triage_res.notes:
            lines.append(f"- Triage note: {n}")

    lines.extend(["", "## Stage Timing (seconds)"])
    for stage, secs in stage_times.items():
        lines.append(f"- {stage}: {secs:.3f}s")
    lines.append(f"- Investigation status: {inv_res.status} ({inv_res.stop_reason})")
    lines.append("")
    return "\n".join(lines)


def run_pipeline(
    bundle_dir: str | Path,
    cfg: dict[str, Any],
    *,
    repo_root: Path = _REPO_ROOT,
    client_override: GovernedClient | None = None,
    record_path: Path | None = None,
    replay_path: Path | None = None,
    wall_clock_budget_s: float = DEFAULT_WALL_CLOCK_BUDGET_S,
    allow_manifest_mismatch: bool = False,
) -> tuple[Package, InvestigationResult, DiagnosisBundle, dict[str, float]]:
    """Run intake -> graph/timeline -> triage -> investigate -> diagnose -> package."""
    resolved = Path(bundle_dir).resolve(strict=True)
    check_bundle_root(resolved, repo_root)

    session = MaskSession()
    stage_times: dict[str, float] = {}
    t_start = time.monotonic()

    t0 = time.monotonic()
    ledger, intake_report = run_intake(resolved, session, repo_root=repo_root)
    stage_times["intake"] = round(time.monotonic() - t0, 4)

    t0 = time.monotonic()
    graph = build_graph(ledger.all())
    timeline, _ = build_timeline(ledger.all())
    stage_times["graph_timeline"] = round(time.monotonic() - t0, 4)

    playbooks, _ = load_playbooks(repo_root / "playbooks")
    token_budget = int(cfg.get("triage_context_token_budget", 5000))
    ctx = build_triage_context(
        intake_report.signals,
        ledger,
        graph,
        timeline,
        intake_report,
        token_budget=token_budget,
    )

    replay_manifest = build_replay_manifest(
        resolved.name, cfg, ledger, repo_root
    )
    if client_override is not None:
        gov = client_override
    else:
        inner, gov_cfg = _build_client_from_config(
            cfg,
            record_path=record_path,
            replay_path=replay_path,
            manifest=replay_manifest if record_path is not None else None,
            expected_manifest=replay_manifest if replay_path is not None else None,
            allow_manifest_mismatch=allow_manifest_mismatch,
        )
        budget = LLMBudget(max_wall_clock_seconds=wall_clock_budget_s)
        gov = GovernedClient(inner, session, config=gov_cfg, budget=budget)

    t0 = time.monotonic()
    triage_res = triage(
        intake_report.signals,
        ctx,
        playbooks,
        gov,
        ledger=ledger,
        mask_session=session,
        graph=graph,
    )
    stage_times["triage"] = round(time.monotonic() - t0, 4)

    t0 = time.monotonic()
    inv_res = investigate(
        resolved,
        triage_res,
        intake_report,
        ledger,
        playbooks,
        gov,
        session,
        graph=graph,
        repo_root=repo_root,
    )
    stage_times["investigate"] = round(time.monotonic() - t0, 4)

    t0 = time.monotonic()
    diag_bundle = diagnose(
        intake_report.signals,
        triage_res,
        inv_res,
        ledger,
        graph,
        gov,
        session,
    )
    stage_times["diagnose"] = round(time.monotonic() - t0, 4)

    total_wall = round(time.monotonic() - t_start, 4)
    stage_times["total"] = total_wall

    title = (
        intake_report.signals[0].summary[:120]
        if intake_report.signals
        else f"Incident {resolved.name}"
    )
    manifest = gov.run_manifest()
    run_manifest = {
        "manifest_version": "1",
        "bundle_id": resolved.name,
        "replay_conditions": replay_manifest,
        "model_manifest": manifest,
    }
    diag_bundle.debug_info["run_manifest"] = run_manifest
    selected_playbook = None
    for pid in triage_res.playbook_ids:
        if pid in playbooks:
            selected_playbook = playbooks[pid]
            break

    pkg = build_package(
        incident_id=resolved.name,
        title=title,
        signals=intake_report.signals,
        triage_res=triage_res,
        inv_res=inv_res,
        ledger=ledger,
        verification=diag_bundle.verification,
        confidence=diag_bundle.confidence,
        symptom=diag_bundle.diagnosis.symptom,
        summary=diag_bundle.diagnosis.summary,
        missing_evidence=diag_bundle.missing_evidence,
        signal_injection_flags=intake_report.signal_injection_flags,
        model_id=str(manifest.get("model_id") or cfg.get("model") or ""),
        model_version=str(manifest.get("model_version") or ""),
        prompt_hashes=list(manifest.get("prompt_hashes") or ()),
        seed=cfg.get("seed"),
        usage_config={
            "provider": cfg.get("provider"),
            "num_ctx": cfg.get("num_ctx"),
            "temperature": float(cfg.get("temperature", 0.0)),
            "triage_context_token_budget": token_budget,
            "wall_clock_budget_seconds": wall_clock_budget_s,
            "stage_times_seconds": stage_times,
            "hardware": str(cfg.get("hardware") or "not specified"),
            "peak_model_memory": str(cfg.get("peak_model_memory") or "not measured"),
            "egress_enabled": bool(cfg.get("egress_enabled", False)),
            "allowed_hosts": list(cfg.get("allowed_hosts") or []),
            "tool_calls_by_source": _count_calls_by_source(inv_res, intake_report.audit_log),
            "bundle_evidence_sha256": replay_manifest["bundle_evidence_sha256"],
            "config_sha256": replay_manifest["config_sha256"],
        },
        playbook=selected_playbook,
        input_tokens=gov.usage.input_tokens,
        output_tokens=gov.usage.output_tokens,
        wall_clock_seconds=total_wall,
        causal_assessment=diag_bundle.diagnosis.causal_assessment,
    )
    return pkg, inv_res, diag_bundle, stage_times


def _count_calls_by_source(
    inv_res: InvestigationResult,
    intake_audit: tuple[Any, ...],
) -> dict[str, int]:
    counts: dict[str, int] = {}
    for entry in (*intake_audit, *inv_res.audit_log):
        src = str(getattr(entry, "source", "unknown"))
        counts[src] = counts.get(src, 0) + 1
    return dict(sorted(counts.items()))


def _write_outputs(
    out_dir: Path,
    pkg: Package,
    inv_res: InvestigationResult,
    diag_bundle: DiagnosisBundle,
    stage_times: dict[str, float],
    triage_res: TriageResult | None = None,
    *,
    debug: bool = False,
) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    package_text = pkg.model_dump_json(indent=2)
    (out_dir / "package.json").write_text(
        package_text,
        encoding="utf-8",
    )
    (out_dir / "package.html").write_text(
        render_package_html(pkg),
        encoding="utf-8",
    )
    rubric_lines = [
        part.strip()
        for part in pkg.diagnosis.confidence.rationale.split(";")
        if part.strip()
    ]
    trace_entries = [t.model_dump(mode="json") for t in inv_res.trace]
    trace_entries.extend(
        [
            {
                "step": "diagnosis_conclusion",
                "detail": pkg.diagnosis.root_cause or "not determined",
                "evidence_ids": sorted({eid for c in pkg.diagnosis.claims for eid in c.evidence_ids}),
                "loop": len(inv_res.loops),
            },
            {
                "step": "confidence_rubric",
                "detail": f"{pkg.diagnosis.confidence.level} ({pkg.diagnosis.confidence.score:.2f})",
                "rubric_lines": rubric_lines,
                "evidence_ids": [],
                "loop": len(inv_res.loops),
            },
            {
                "step": "missing_evidence",
                "detail": f"{len(pkg.diagnosis.missing_evidence)} missing evidence item(s)",
                "items": list(pkg.diagnosis.missing_evidence),
                "evidence_ids": [],
                "loop": len(inv_res.loops),
            },
        ]
    )
    trace_payload = {
        "status": inv_res.status,
        "stop_reason": inv_res.stop_reason,
        "trace": trace_entries,
        "audit_log": [a.model_dump(mode="json") for a in inv_res.audit_log],
        "verification": diag_bundle.verification.model_dump(mode="json"),
    }
    (out_dir / "trace.json").write_text(
        json.dumps(trace_payload, indent=2),
        encoding="utf-8",
    )
    (out_dir / "usage.json").write_text(
        pkg.usage.model_dump_json(indent=2),
        encoding="utf-8",
    )
    dummy_triage = triage_res or TriageResult(
        is_real_incident=pkg.incident.is_real_incident,
        real_vs_false_reason="",
        failure_domain=pkg.incident.failure_domain,
        severity=pkg.incident.severity,
        severity_justification=pkg.incident.severity_justification,
    )
    (out_dir / "reasoning.md").write_text(
        _format_reasoning_md(pkg, dummy_triage, inv_res, diag_bundle, stage_times),
        encoding="utf-8",
    )
    run_manifest_payload = diag_bundle.debug_info.get("run_manifest")
    if not isinstance(run_manifest_payload, dict):
        run_manifest_payload = {
            "manifest_version": "1",
            "bundle_id": pkg.incident.id,
            "model_manifest": {
                "model_id": pkg.usage.model,
                "model_version": pkg.usage.version,
                "seed": pkg.usage.seed,
                "prompt_hashes": list(pkg.usage.prompt_hashes),
            },
            "replay_conditions": {
                "bundle_evidence_sha256": pkg.usage.config.get("bundle_evidence_sha256", ""),
                "config_sha256": pkg.usage.config.get("config_sha256", ""),
            },
        }
    (out_dir / "run_manifest.json").write_text(
        json.dumps(run_manifest_payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    ledger_integrity = verify_ledger_integrity(pkg.investigation.evidence)
    integrity_payload = {
        "integrity_version": "1",
        "package_sha256": _sha256_text(package_text),
        "package_id": pkg.incident.id,
        "ledger": {
            "verified": ledger_integrity.verified,
            "entry_count": ledger_integrity.entry_count,
            "head_hash": ledger_integrity.head_hash,
            "errors": list(ledger_integrity.errors),
        },
        "evidence": [
            {
                "id": ev.id,
                "content_sha256": (ev.metadata.get("provenance") or {}).get("content_sha256"),
                "entry_hash": (ev.metadata.get("provenance") or {}).get("entry_hash"),
            }
            for ev in pkg.investigation.evidence
        ],
        "run_manifest_sha256": _sha256_text(
            json.dumps(run_manifest_payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        ),
    }
    (out_dir / "integrity.json").write_text(
        json.dumps(integrity_payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    if debug:
        (out_dir / "diagnose_debug.json").write_text(
            json.dumps(diag_bundle.debug_info, indent=2),
            encoding="utf-8",
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run full Level 1 incident-agent pipeline.")
    parser.add_argument("bundle_dir", type=Path, help="Path to incident bundle directory")
    parser.add_argument("--config", type=Path, default=Path("config/llm.yaml"))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--record", type=Path, default=None)
    mode.add_argument("--replay", type=Path, default=None)
    parser.add_argument("--out-dir", type=Path, default=None)
    parser.add_argument("--debug", action="store_true", help="Write diagnose_debug.json")
    args = parser.parse_args(argv)

    try:
        cfg = _load_config(args.config)
        pkg, inv_res, diag_bundle, stage_times = run_pipeline(
            args.bundle_dir,
            cfg,
            record_path=args.record,
            replay_path=args.replay,
        )
    except (BundleSafetyError, FileNotFoundError, ValueError) as exc:
        print(f"ERROR: {exc}")
        return 1
    except LLMError as exc:
        print(f"ERROR: Model call failed: {exc}")
        return 1

    out_dir = args.out_dir or (Path("outputs") / "runs" / args.bundle_dir.resolve().name)
    _write_outputs(out_dir, pkg, inv_res, diag_bundle, stage_times, debug=args.debug)

    print(f"Incident: {pkg.incident.id}")
    print(f"Confidence: {pkg.diagnosis.confidence.level} ({pkg.diagnosis.confidence.score:.2f})")
    print(f"Root cause: {pkg.diagnosis.root_cause or 'None (not verified)'}")
    print(
        "Stages: "
        + ", ".join(f"{k}={v:.3f}s" for k, v in stage_times.items())
    )
    print(f"Outputs written to: {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
