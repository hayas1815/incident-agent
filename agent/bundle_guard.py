"""Bundle root path guard and factory (path resolution only, no file reads)."""

from __future__ import annotations

from pathlib import Path

from broker.file_source import FileReadOnlySource
from broker.sources import Clock


class BundleSafetyError(Exception):
    """Raised when a bundle root violates repository isolation rules."""


def check_bundle_root(root: str | Path, repo_root: str | Path) -> Path:
    """Refuse ``root`` if it equals ``repo_root`` or contains ``<repo_root>/tests/expected``.

    A bundle under ``tests/incidents/<name>/`` or a checkout that merely contains
    a folder named ``agent/`` or ``tests/expected/`` elsewhere is allowed.
    """
    resolved_root = Path(root).resolve(strict=False)
    resolved_repo = Path(repo_root).resolve(strict=False)
    expected_dir = resolved_repo / "tests" / "expected"

    if resolved_root == resolved_repo:
        raise BundleSafetyError(
            f"Bundle root must not be the repository root: {resolved_root}"
        )
    if expected_dir.is_relative_to(resolved_root):
        raise BundleSafetyError(
            f"Bundle root must not contain expected answers directory: {expected_dir}"
        )
    if resolved_root.is_relative_to(expected_dir):
        raise BundleSafetyError(
            f"Bundle root must not be inside expected answers directory: {expected_dir}"
        )
    return resolved_root


def make_bundle_source(
    root: str | Path,
    *,
    name: str = "files",
    max_bytes: int = 65_536,
    max_list_entries: int = 200,
    max_search_hits: int = 100,
    clock: Clock | None = None,
) -> FileReadOnlySource:
    """Create a ``FileReadOnlySource`` with ``mark_escaping_symlinks=True``."""
    return FileReadOnlySource(
        root,
        name=name,
        max_bytes=max_bytes,
        max_list_entries=max_list_entries,
        max_search_hits=max_search_hits,
        mark_escaping_symlinks=True,
        clock=clock,
    )
