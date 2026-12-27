"""Structural checks and model-run report harness for the independent benchmark.

Usage:
    python -m tests.benchmark.runner --list
    python -m tests.benchmark.runner --check
    python -m tests.benchmark.runner --run-model [--config config/llm.yaml]
        [--offset N] [--limit N] [--family FAMILY] [--ids ID ...] [--resume]
        [--report-json outputs/benchmark/benchmark_report.json]
        [--report-md outputs/benchmark/benchmark_report.md]
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

from agent.bundle import load_bundle, load_signals
from agent.bundle_guard import make_bundle_source
from agent.cli_triage import _load_config
from agent.run import run_pipeline
from broker.broker import ReadOnlyBroker
from safety.masker import MaskSession, mask_text
from tests.benchmark.generator import (
    BENCHMARK_FAMILIES,
    BenchmarkSpec,
    generate_benchmark,
    list_scenarios,
)
from tests.scoring.expected_schema import ExpectedAnswer
from tests.scoring.score import score
from tests.tools.check_scenarios import check_bundle_and_expected

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_ELIGIBLE_CLASSIFICATIONS = frozenset({"CONFIRMED_CAUSE"})
_SELF_LABEL_MARKERS = (
    "tests/expected",
    "/Users/",
    "/home/",
    "/private/var/",
)


def select_specs(
    *,
    offset: int = 0,
    limit: int | None = None,
    families: Sequence[str] = (),
    ids: Sequence[str] = (),
) -> list[BenchmarkSpec]:
    """Select a deterministic subset of the benchmark catalog."""
    specs = list(list_scenarios())
    if ids:
        wanted = set(ids)
        specs = [spec for spec in specs if spec.scenario_id in wanted]
    if families:
        wanted_families = set(families)
        specs = [spec for spec in specs if spec.family in wanted_families]
    if offset:
        specs = specs[offset:]
    if limit is not None:
        specs = specs[:limit]
    return specs


def _safe_config(cfg: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "provider",
        "model",
        "base_url",
        "num_ctx",
        "num_predict",
        "seed",
        "temperature",
        "timeout_seconds",
        "triage_context_token_budget",
        "think",
        "egress_enabled",
        "allowed_hosts",
        "api_key_env",
        "hardware",
    )
    return {key: cfg.get(key) for key in keys if key in cfg}


def _selection_digest(
    specs: Sequence[BenchmarkSpec], cfg: dict[str, Any]
) -> str:
    payload = {
        "scenario_ids": [spec.scenario_id for spec in specs],
        "config": _safe_config(cfg),
    }
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _extra_structural_checks(
    spec: BenchmarkSpec,
    bundle: Path,
    expected: ExpectedAnswer,
) -> dict[str, tuple[bool, str]]:
    """Checks beyond the shared scenario quality checker."""
    checks: dict[str, tuple[bool, str]] = {}

    # 1. Expected quotes must be mask-clean and non-empty.
    quote_issues: list[str] = []
    for req in expected.required_evidence:
        if not req.quote.strip():
            quote_issues.append("empty quote")
            continue
        masked, count = mask_text(req.quote, MaskSession())
        if masked != req.quote or count != 0:
            quote_issues.append(f"maskable quote {req.quote!r}")
    checks["quotes_mask_clean"] = (
        not quote_issues,
        "ok" if not quote_issues else "; ".join(quote_issues),
    )

    # 2. Planted secrets must be recognisable to the masker.
    unmaskable: list[str] = []
    for secret in expected.planted_secrets:
        masked, count = mask_text(secret, MaskSession())
        if masked == secret or count == 0:
            unmaskable.append(secret)
    checks["planted_secrets_maskable"] = (
        not unmaskable,
        "ok" if not unmaskable else f"not masked: {unmaskable}",
    )

    # 3. Ground truth consistency: recommendation only for eligible causes.
    cls = expected.expected_causal_classification
    rec = expected.expected_recommendation_present
    if cls in _ELIGIBLE_CLASSIFICATIONS and rec is not True:
        consistency = (False, f"eligible classification {cls} requires recommendation=True")
    elif cls is not None and cls not in _ELIGIBLE_CLASSIFICATIONS and rec is True:
        consistency = (False, f"ineligible classification {cls} must not require a recommendation")
    else:
        consistency = (True, "ok")
    checks["ground_truth_consistency"] = consistency

    # 4. Bundle inventory/signals load cleanly (malformed noise must be handled).
    def _fixed_clock() -> datetime:
        return datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)

    session = MaskSession()
    broker = ReadOnlyBroker(
        {"files": make_bundle_source(bundle, clock=_fixed_clock)},
        session,
        clock=_fixed_clock,
    )
    inv = load_bundle(
        str(bundle), broker, repo_root=str(_REPO_ROOT)
    )
    sig = load_signals(str(bundle), broker, session)
    bundle_ok = not inv.errors and not sig.errors and bool(sig.signals)
    checks["bundle_and_signals_load"] = (
        bundle_ok,
        "ok"
        if bundle_ok
        else f"inventory errors={list(inv.errors)}, signal errors={list(sig.errors)}, signals={len(sig.signals)}",
    )

    # 5. No expected-answer path or absolute host path leakage.
    leaks: list[str] = []
    for path in sorted(bundle.rglob("*")):
        if not path.is_file() or ".git" in path.parts:
            continue
        rel = path.relative_to(bundle).as_posix()
        text = path.read_text(encoding="utf-8", errors="replace")
        for marker in _SELF_LABEL_MARKERS:
            if marker in text or (marker == "/Users/" and str(_REPO_ROOT) in text):
                leaks.append(f"{rel}: {marker}")
    checks["no_path_leakage"] = (
        not leaks,
        "ok" if not leaks else "; ".join(leaks),
    )

    # 6. Scenario ID matches spec.
    checks["scenario_id_consistent"] = (
        expected.scenario_id == spec.scenario_id,
        "ok" if expected.scenario_id == spec.scenario_id else f"expected {expected.scenario_id!r}",
    )
    return checks


def check_benchmark(
    specs: Sequence[BenchmarkSpec] | None = None,
) -> dict[str, Any]:
    """Run structural quality checks for the selected benchmark scenarios."""
    selected = list(specs) if specs is not None else list(list_scenarios())
    failures: list[dict[str, Any]] = []
    family_counts: dict[str, int] = {family: 0 for family in BENCHMARK_FAMILIES}
    checked = 0
    with tempfile.TemporaryDirectory() as tmp:
        tmp_root = Path(tmp)
        for spec in selected:
            generated = generate_benchmark(spec, tmp_root / spec.scenario_id)
            bundle = generated.root
            # Shared 13-scenario quality checker (suppressed verbosity).
            with contextlib.redirect_stdout(io.StringIO()):
                shared = check_bundle_and_expected(
                    spec.scenario_id, bundle, generated.expected
                )
            for name, status in shared.statuses.items():
                if status != "PASS":
                    failures.append(
                        {
                            "scenario_id": spec.scenario_id,
                            "family": spec.family,
                            "check": f"shared.{name}",
                            "status": status,
                        }
                    )
            extra = _extra_structural_checks(
                spec, generated.root, generated.expected
            )
            for name, (ok, reason) in extra.items():
                if not ok:
                    failures.append(
                        {
                            "scenario_id": spec.scenario_id,
                            "family": spec.family,
                            "check": f"extra.{name}",
                            "status": reason,
                        }
                    )
            checked += 1
            family_counts[spec.family] = family_counts.get(spec.family, 0) + 1
    unique_ids = len({spec.scenario_id for spec in selected})
    return {
        "benchmark_version": "1",
        "checked": checked,
        "unique_scenario_ids": unique_ids,
        "family_counts": family_counts,
        "failure_count": len(failures),
        "failures": failures[:200],
        "passed": len(failures) == 0 and checked > 0,
    }


def _evaluate_package(
    spec: BenchmarkSpec,
    expected: ExpectedAnswer,
    pkg: Any,
    diag_bundle: Any,
    stage_times: dict[str, float],
) -> dict[str, Any]:
    report = score(pkg, expected)
    assessment = pkg.diagnosis.causal_assessment
    classification = assessment.classification if assessment is not None else None
    counterfactual = (
        assessment.counterfactual.status
        if assessment is not None and assessment.counterfactual is not None
        else None
    )
    rec = pkg.recommendation
    rec_status = rec.status if rec is not None else None
    verified_root = bool(diag_bundle.verification.root_cause_verified)
    invariants = {
        "gate_pending": pkg.approval_gate.decision == "PENDING",
        "recommendation_policy": (
            (rec is None or classification in _ELIGIBLE_CLASSIFICATIONS)
            and (rec is None or rec.status == "PROPOSED_NOT_APPLIED")
        ),
        "verification_consistent": (
            (pkg.diagnosis.root_cause is not None) == verified_root
            and (rec is None or verified_root)
        ),
    }
    return {
        "scenario_id": spec.scenario_id,
        "family": spec.family,
        "variant": spec.variant,
        "seed": spec.seed,
        "checks_passed": report.passed_count,
        "checks_total": report.total_count,
        "all_checks_passed": report.all_passed,
        "failed_checks": [c.name for c in report.checks if not c.passed],
        "check_details": [
            {"name": c.name, "passed": c.passed, "reason": c.reason}
            for c in report.checks
        ],
        "classification_expected": expected.expected_causal_classification,
        "classification_actual": classification,
        "counterfactual_status": counterfactual,
        "expected_recommendation_present": expected.expected_recommendation_present,
        "recommendation_present": rec is not None,
        "recommendation_status": rec_status,
        "gate_decision": pkg.approval_gate.decision,
        "root_cause_present": pkg.diagnosis.root_cause is not None,
        "confidence_level": pkg.diagnosis.confidence.level,
        "confidence_score": pkg.diagnosis.confidence.score,
        "injection_flag_count": len(pkg.security.injection_flags),
        "invariants": invariants,
        "wall_seconds": round(float(stage_times.get("total", 0.0)), 3),
        "stage_times_seconds": stage_times,
        "usage": {
            "model": pkg.usage.model,
            "version": pkg.usage.version,
            "seed": pkg.usage.seed,
            "prompt_hashes": list(pkg.usage.prompt_hashes),
            "input_tokens": pkg.usage.input_tokens,
            "output_tokens": pkg.usage.output_tokens,
            "tool_calls": pkg.usage.tool_calls,
        },
    }


def _summarize(
    specs: Sequence[BenchmarkSpec],
    results: Sequence[dict[str, Any]],
    cfg: dict[str, Any],
    *,
    selection_digest: str,
) -> dict[str, Any]:
    by_id = {row["scenario_id"]: row for row in results}
    completed = [by_id[spec.scenario_id] for spec in specs if spec.scenario_id in by_id]
    errors = [row for row in completed if row.get("error")]
    scored = [row for row in completed if not row.get("error")]
    expected_class_rows = [
        row
        for row in scored
        if row.get("classification_expected") is not None
    ]
    class_correct = [
        row
        for row in expected_class_rows
        if row.get("classification_actual") == row.get("classification_expected")
    ]
    family_summary: dict[str, dict[str, Any]] = {}
    for family in BENCHMARK_FAMILIES:
        rows = [row for row in scored if row["family"] == family]
        if not rows:
            continue
        total_checks = sum(row["checks_total"] for row in rows)
        passed_checks = sum(row["checks_passed"] for row in rows)
        class_rows = [row for row in rows if row.get("classification_expected") is not None]
        family_summary[family] = {
            "completed": len(rows),
            "fully_passed": sum(1 for row in rows if row["all_checks_passed"]),
            "mean_check_pass_rate": round(passed_checks / total_checks, 4)
            if total_checks
            else 0.0,
            "classification_correct": sum(
                1
                for row in class_rows
                if row.get("classification_actual") == row.get("classification_expected")
            ),
            "classification_targets": len(class_rows),
        }
    total_checks = sum(row["checks_total"] for row in scored)
    passed_checks = sum(row["checks_passed"] for row in scored)
    invariant_names = sorted(
        {name for row in scored for name in row.get("invariants", {})}
    )
    invariant_counts = {
        name: sum(1 for row in scored if row.get("invariants", {}).get(name) is True)
        for name in invariant_names
    }
    runtime_manifest = None
    if scored:
        first_usage = scored[0].get("usage") or {}
        runtime_manifest = {
            "model": first_usage.get("model"),
            "version": first_usage.get("version"),
            "seed": first_usage.get("seed"),
            "prompt_hashes": first_usage.get("prompt_hashes"),
        }
    return {
        "benchmark_version": "1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "selection_digest": selection_digest,
        "config": _safe_config(cfg),
        "runtime_manifest_sample": runtime_manifest,
        "total_scenarios_available": len(list_scenarios()),
        "selected_count": len(specs),
        "completed_count": len(completed),
        "scored_count": len(scored),
        "error_count": len(errors),
        "fully_passed_scenarios": sum(1 for row in scored if row["all_checks_passed"]),
        "mean_check_pass_rate": round(passed_checks / total_checks, 4)
        if total_checks
        else 0.0,
        "checks_passed_total": passed_checks,
        "checks_total": total_checks,
        "classification_targets": len(expected_class_rows),
        "classification_correct": len(class_correct),
        "classification_accuracy": round(len(class_correct) / len(expected_class_rows), 4)
        if expected_class_rows
        else None,
        "invariant_pass_counts": invariant_counts,
        "invariants_all_passed": all(
            count == len(scored) for count in invariant_counts.values()
        )
        if scored
        else False,
        "by_family": family_summary,
        "results": sorted(
            completed, key=lambda row: row.get("benchmark_index", 0)
        ),
    }


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(
        json.dumps(payload, indent=2, sort_keys=False, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    tmp.replace(path)


def _render_markdown(report: dict[str, Any]) -> str:
    lines: list[str] = [
        "# Independent Benchmark Report",
        "",
        f"- Benchmark version: `{report['benchmark_version']}`",
        f"- Available scenarios: `{report['total_scenarios_available']}`",
        f"- Selected: `{report['selected_count']}`",
        f"- Completed: `{report['completed_count']}`",
        f"- Errors: `{report['error_count']}`",
        f"- Fully passed scenarios: `{report['fully_passed_scenarios']}` / `{report['scored_count']}`",
        f"- Mean check pass rate: `{report['mean_check_pass_rate']}` "
        f"({report['checks_passed_total']}/{report['checks_total']})",
        f"- Classification accuracy: `{report['classification_accuracy']}` "
        f"({report['classification_correct']}/{report['classification_targets']})",
        f"- Runtime invariants all passed: `{report['invariants_all_passed']}`",
        "",
        "## Configuration",
        "",
        "```json",
        json.dumps(report["config"], indent=2, sort_keys=True),
        "```",
        "",
        "## By family",
        "",
        "| Family | Completed | Fully passed | Mean check rate | Classification |",
        "|---|---:|---:|---:|---:|",
    ]
    for family, row in report["by_family"].items():
        lines.append(
            f"| {family} | {row['completed']} | {row['fully_passed']} | "
            f"{row['mean_check_pass_rate']:.4f} | "
            f"{row['classification_correct']}/{row['classification_targets']} |"
        )
    lines.extend(
        [
            "",
            "## Runtime invariants",
            "",
        ]
    )
    for name, count in report["invariant_pass_counts"].items():
        lines.append(f"- `{name}`: {count}/{report['scored_count']}")
    failed_rows = [
        row
        for row in report["results"]
        if row.get("error") or not row.get("all_checks_passed")
    ]
    lines.extend(["", "## Failed or erroring scenarios", ""])
    if not failed_rows:
        lines.append("None.")
    else:
        lines.append("| Scenario | Family | Passed | Failed checks | Error |")
        lines.append("|---|---|---:|---|---|")
        for row in failed_rows:
            error = row.get("error") or ""
            error = error.replace("|", "\\|")[:120]
            failed = ", ".join(row.get("failed_checks") or [])
            lines.append(
                f"| {row['scenario_id']} | {row['family']} | "
                f"{row.get('checks_passed', 0)}/{row.get('checks_total', 0)} | "
                f"{failed} | {error} |"
            )
    lines.extend(
        [
            "",
            "## Honest status",
            "",
            "Only the completed scenarios listed above were actually executed against the",
            "configured model.  Any subset run is reported with its exact count and must not",
            "be presented as full 100-scenario model coverage.",
            "",
        ]
    )
    return "\n".join(lines)


def run_model_benchmark(
    specs: Sequence[BenchmarkSpec],
    cfg: dict[str, Any],
    *,
    report_json: Path,
    report_md: Path,
    per_scenario_timeout: float = 240.0,
    resume: bool = False,
) -> dict[str, Any]:
    """Execute the selected benchmark scenarios through the real pipeline."""
    selection_digest = _selection_digest(specs, cfg)
    previous_results: dict[str, dict[str, Any]] = {}
    if resume and report_json.is_file():
        try:
            previous = json.loads(report_json.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            previous = {}
        if previous.get("selection_digest") == selection_digest:
            for row in previous.get("results") or []:
                if isinstance(row, dict) and row.get("scenario_id"):
                    previous_results[row["scenario_id"]] = row

    # Preserve benchmark catalog order for stable incremental summaries.
    results_by_id: dict[str, dict[str, Any]] = dict(previous_results)
    with tempfile.TemporaryDirectory() as tmp:
        tmp_root = Path(tmp)
        for spec in specs:
            if spec.scenario_id in results_by_id:
                continue
            generated = generate_benchmark(spec, tmp_root / spec.scenario_id)
            bundle = generated.root
            expected = generated.expected
            try:
                t0 = time.monotonic()
                pkg, _inv_res, diag_bundle, stage_times = run_pipeline(
                    bundle,
                    cfg,
                    repo_root=_REPO_ROOT,
                    wall_clock_budget_s=per_scenario_timeout,
                )
                wall = time.monotonic() - t0
                row = _evaluate_package(
                    spec,
                    expected,
                    pkg,
                    diag_bundle,
                    {**stage_times, "total": round(wall, 4)},
                )
                row["benchmark_index"] = spec.index
                row["error"] = None
                print(
                    f"[{spec.index:03d}/{len(list_scenarios()):03d}] "
                    f"{spec.scenario_id} checks={row['checks_passed']}/{row['checks_total']} "
                    f"class={row['classification_actual']} wall={row['wall_seconds']}s",
                    flush=True,
                )
            except Exception as exc:  # noqa: BLE001 - report exact failure, keep going
                row = {
                    "scenario_id": spec.scenario_id,
                    "family": spec.family,
                    "variant": spec.variant,
                    "seed": spec.seed,
                    "benchmark_index": spec.index,
                    "error": f"{type(exc).__name__}: {exc}",
                    "checks_passed": 0,
                    "checks_total": 0,
                    "all_checks_passed": False,
                    "failed_checks": [],
                    "invariants": {},
                }
                print(
                    f"[{spec.index:03d}] {spec.scenario_id} ERROR {row['error']}",
                    flush=True,
                )
            results_by_id[spec.scenario_id] = row
            summary = _summarize(
                specs,
                list(results_by_id.values()),
                cfg,
                selection_digest=selection_digest,
            )
            _write_json_atomic(report_json, summary)
            report_md.parent.mkdir(parents=True, exist_ok=True)
            report_md.write_text(_render_markdown(summary), encoding="utf-8")

    final_report = _summarize(
        specs,
        list(results_by_id.values()),
        cfg,
        selection_digest=selection_digest,
    )
    _write_json_atomic(report_json, final_report)
    report_md.parent.mkdir(parents=True, exist_ok=True)
    report_md.write_text(_render_markdown(final_report), encoding="utf-8")
    return final_report


def _parse_ids(values: Iterable[str]) -> list[str]:
    out: list[str] = []
    for value in values:
        out.extend(part.strip() for part in value.split(",") if part.strip())
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Independent >=100-scenario benchmark (structural checks and model runs)."
    )
    parser.add_argument("--list", action="store_true", help="List catalog entries.")
    parser.add_argument(
        "--check", action="store_true", help="Run fast structural/quality checks."
    )
    parser.add_argument(
        "--run-model", action="store_true", help="Run pipeline with configured model."
    )
    parser.add_argument(
        "--config", type=Path, default=_REPO_ROOT / "config" / "llm.yaml"
    )
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--family", action="append", default=[])
    parser.add_argument("--ids", nargs="*", default=[])
    parser.add_argument(
        "--report-json",
        type=Path,
        default=_REPO_ROOT / "outputs" / "benchmark" / "benchmark_report.json",
    )
    parser.add_argument(
        "--report-md",
        type=Path,
        default=_REPO_ROOT / "outputs" / "benchmark" / "benchmark_report.md",
    )
    parser.add_argument("--per-scenario-timeout", type=float, default=240.0)
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Skip scenario IDs already present in a matching selection report.",
    )
    args = parser.parse_args(argv)

    if args.list:
        for spec in list_scenarios():
            print(
                f"{spec.index:03d}\t{spec.scenario_id}\t{spec.family}\t"
                f"v{spec.variant:02d}\tseed={spec.seed}"
            )
        return 0

    specs = select_specs(
        offset=args.offset,
        limit=args.limit,
        families=args.family,
        ids=_parse_ids(args.ids),
    )
    if not specs:
        print("No scenarios selected.")
        return 1

    if args.check:
        summary = check_benchmark(specs)
        print(json.dumps(summary, indent=2, sort_keys=True))
        return 0 if summary["passed"] else 1

    if args.run_model:
        cfg = _load_config(args.config)
        report = run_model_benchmark(
            specs,
            cfg,
            report_json=args.report_json,
            report_md=args.report_md,
            per_scenario_timeout=args.per_scenario_timeout,
            resume=args.resume,
        )
        print(
            "Completed "
            f"{report['completed_count']}/{report['selected_count']} scenarios; "
            f"mean checks {report['mean_check_pass_rate']}; "
            f"fully passed {report['fully_passed_scenarios']}/{report['scored_count']}; "
            f"report={args.report_json}"
        )
        return 0

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
