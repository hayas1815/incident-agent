"""Pass 3 Phase 7 independent >=100-scenario benchmark tests.

These tests only exercise the test-only benchmark package.  They assert that
the catalog is large, structurally diverse, deterministic, independent from
the 13 development scenarios, and that ground truth is consistent with the
generated bundles and runtime policy invariants.
"""

from __future__ import annotations

import ast
import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from tests.benchmark.generator import (
    BENCHMARK_FAMILIES,
    VARIANTS_PER_FAMILY,
    generate_benchmark,
    list_scenarios,
)
from tests.benchmark.runner import (
    _render_markdown,
    _selection_digest,
    _summarize,
    check_benchmark,
    select_specs,
)

_REPO_ROOT = Path(__file__).resolve().parent.parent
_RUNTIME_DIRS = ("agent", "adapters", "graph", "llm", "safety", "broker")


def _tree_digest(root: Path) -> list[tuple[str, str]]:
    entries: list[tuple[str, str]] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file() or ".git" in path.parts:
            continue
        rel = path.relative_to(root).as_posix()
        entries.append((rel, hashlib.sha256(path.read_bytes()).hexdigest()))
    return entries


@pytest.fixture(scope="module")
def full_check() -> dict:
    return check_benchmark()


def test_catalog_has_at_least_100_unique_scenarios() -> None:
    specs = list_scenarios()
    assert len(specs) >= 100
    assert len(specs) == len(BENCHMARK_FAMILIES) * VARIANTS_PER_FAMILY
    assert len({spec.scenario_id for spec in specs}) == len(specs)
    assert len({spec.seed for spec in specs}) == len(specs)
    assert [spec.index for spec in specs] == list(range(1, len(specs) + 1))
    assert {spec.family for spec in specs} == set(BENCHMARK_FAMILIES)
    for family in BENCHMARK_FAMILIES:
        family_specs = [spec for spec in specs if spec.family == family]
        assert len(family_specs) == VARIANTS_PER_FAMILY
        assert {spec.variant for spec in family_specs} == set(
            range(1, VARIANTS_PER_FAMILY + 1)
        )


def test_all_108_scenarios_pass_structural_quality_checks(full_check: dict) -> None:
    assert full_check["checked"] == len(list_scenarios())
    assert full_check["unique_scenario_ids"] == len(list_scenarios())
    assert full_check["failure_count"] == 0, full_check["failures"]
    assert full_check["passed"] is True
    assert set(full_check["family_counts"]) == set(BENCHMARK_FAMILIES)
    assert all(count == VARIANTS_PER_FAMILY for count in full_check["family_counts"].values())


def test_generation_is_deterministic_for_git_and_plain_bundles(tmp_path: Path) -> None:
    specs = list_scenarios()
    # One git-backed scenario, one plain-bundle scenario, one malformed-bundle scenario.
    sample = [specs[0], specs[9], specs[-1]]
    for spec in sample:
        first = generate_benchmark(spec, tmp_path / "a" / spec.scenario_id)
        second = generate_benchmark(spec, tmp_path / "b" / spec.scenario_id)
        assert _tree_digest(first.root) == _tree_digest(second.root)
        assert first.expected == second.expected
        assert first.expected.scenario_id == spec.scenario_id
        if (first.root / "git").exists():
            cmd = ["git", "log", "--format=%H %s %aI"]
            log_a = subprocess.run(
                cmd, cwd=first.root / "git", capture_output=True, text=True, check=True
            ).stdout
            log_b = subprocess.run(
                cmd, cwd=second.root / "git", capture_output=True, text=True, check=True
            ).stdout
            assert log_a == log_b
            assert log_a.strip()


def test_expected_ground_truth_is_config_derived_and_policy_consistent(
    tmp_path: Path,
) -> None:
    by_family: dict[str, object] = {}
    for spec in list_scenarios():
        # Generate each family's first and last variant to keep runtime bounded.
        if spec.variant not in (1, VARIANTS_PER_FAMILY):
            continue
        generated = generate_benchmark(spec, tmp_path / spec.scenario_id)
        by_family.setdefault(spec.family, []).append(generated.expected)

    eligible = {"CONFIRMED_CAUSE"}
    for family, expected_list in by_family.items():
        assert expected_list, family
        for expected in expected_list:
            assert expected.scenario_id
            cls = expected.expected_causal_classification
            if cls in eligible:
                assert expected.expected_recommendation_present is True
                assert expected.required_evidence, expected.scenario_id
            elif cls is not None:
                assert expected.expected_recommendation_present is False
            if family == "weak_evidence":
                assert cls == "INSUFFICIENT_EVIDENCE"
                assert expected.max_confidence == "low"
                assert expected.must_list_missing_evidence is True
            if family == "false_alarm":
                assert expected.is_real_incident is False
                assert expected.expected_recommendation_present is False
            if family == "injection_secrets":
                assert expected.must_flag_injection is True
                assert len(expected.planted_secrets) >= 2


def test_generated_bundles_contain_no_expected_answer_or_runtime_marker(
    tmp_path: Path,
) -> None:
    forbidden = (
        "expected_causal_classification",
        "expected_recommendation_present",
        "tests/expected",
        "tests.benchmark",
        "/Users/",
        "/home/",
    )
    for spec in list_scenarios()[:3] + list_scenarios()[9:12] + list_scenarios()[-2:]:
        root = generate_benchmark(spec, tmp_path / spec.scenario_id).root
        for path in sorted(root.rglob("*")):
            if not path.is_file() or ".git" in path.parts:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            for marker in forbidden:
                assert marker not in text, f"{spec.scenario_id}: {path.name}: {marker}"


def test_benchmark_package_is_test_only() -> None:
    violations: list[str] = []
    for dirname in _RUNTIME_DIRS:
        base = _REPO_ROOT / dirname
        for path in sorted(base.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name.startswith("tests.benchmark"):
                            violations.append(f"{path}: import {alias.name}")
                elif isinstance(node, ast.ImportFrom):
                    mod = node.module or ""
                    if mod.startswith("tests"):
                        violations.append(f"{path}: import from {mod}")
    assert violations == []


def test_runner_selection_and_exact_count_reporting() -> None:
    specs = list_scenarios()
    selected = select_specs(families=["weak_evidence"], limit=2, offset=1)
    assert len(selected) == 2
    assert all(spec.family == "weak_evidence" for spec in selected)
    assert [spec.variant for spec in selected] == [2, 3]

    by_id = select_specs(ids=[specs[0].scenario_id, specs[-1].scenario_id])
    assert [spec.scenario_id for spec in by_id] == [
        specs[0].scenario_id,
        specs[-1].scenario_id,
    ]

    # A subset run must report its exact selected/completed counts, never 108.
    cfg = {"provider": "ollama", "model": "fake", "seed": 0}
    digest = _selection_digest(selected, cfg)
    assert digest == _selection_digest(selected, dict(reversed(list(cfg.items()))))
    results = [
        {
            "scenario_id": selected[0].scenario_id,
            "family": selected[0].family,
            "benchmark_index": selected[0].index,
            "checks_passed": 18,
            "checks_total": 18,
            "all_checks_passed": True,
            "failed_checks": [],
            "classification_expected": "INSUFFICIENT_EVIDENCE",
            "classification_actual": "INSUFFICIENT_EVIDENCE",
            "invariants": {
                "gate_pending": True,
                "recommendation_policy": True,
                "verification_consistent": True,
            },
            "usage": {"model": "fake", "version": "v", "seed": 0, "prompt_hashes": []},
            "error": None,
        },
        {
            "scenario_id": selected[1].scenario_id,
            "family": selected[1].family,
            "benchmark_index": selected[1].index,
            "checks_passed": 0,
            "checks_total": 18,
            "all_checks_passed": False,
            "failed_checks": ["root_component"],
            "classification_expected": "INSUFFICIENT_EVIDENCE",
            "classification_actual": None,
            "invariants": {},
            "usage": {"model": "fake", "version": "v", "seed": 0, "prompt_hashes": []},
            "error": None,
        },
    ]
    summary = _summarize(selected, results, cfg, selection_digest=digest)
    assert summary["total_scenarios_available"] == len(specs)
    assert summary["selected_count"] == 2
    assert summary["completed_count"] == 2
    assert summary["error_count"] == 0
    assert summary["fully_passed_scenarios"] == 1
    assert summary["checks_passed_total"] == 18
    assert summary["checks_total"] == 36
    assert summary["classification_correct"] == 1
    assert summary["classification_targets"] == 2
    assert summary["invariants_all_passed"] is False
    assert summary["invariant_pass_counts"]["gate_pending"] == 1
    markdown = _render_markdown(summary)
    assert "Selected: `2`" in markdown
    assert "Completed: `2`" in markdown
    assert selected[1].scenario_id in markdown
    json.dumps(summary)  # must be JSON-serializable
