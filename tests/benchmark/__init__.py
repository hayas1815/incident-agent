"""Independent test-only structural benchmark for Pass 3.

Nothing in this package is imported by production code (``agent/``, ``broker/``,
``adapters/``).  Scenarios are generated deterministically from parameters and
expected answers are derived from the same configuration that writes each
bundle.  The existing 13-scenario development set remains untouched.
"""

from tests.benchmark.generator import (
    BENCHMARK_FAMILIES,
    VARIANTS_PER_FAMILY,
    BenchmarkSpec,
    GeneratedScenario,
    generate_benchmark,
    list_scenarios,
)

__all__ = [
    "BENCHMARK_FAMILIES",
    "BenchmarkSpec",
    "GeneratedScenario",
    "VARIANTS_PER_FAMILY",
    "generate_benchmark",
    "list_scenarios",
]
