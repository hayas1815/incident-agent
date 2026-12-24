"""Scan all git-tracked files for secret/token patterns and PII (Step 12).

Reuses ``safety.masker.mask_text`` so detection stays aligned with the runtime
masker. Documented fake test values are permitted only under ``tests/`` and
``tests/fixtures/``. Known false positives outside ``tests/`` must be listed
in ``tests/tools/secret_scan_allow.txt`` (tab-separated: path, exact snippet,
justification). Exits non-zero on any unallowlisted hit.

Usage:
    python -m tests.tools.secret_scan
"""

from __future__ import annotations

import argparse
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from safety.masker import MaskSession, mask_text

_ALLOWED_PREFIXES = ("tests/", "tests/fixtures/")
_SKIP_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".gif", ".zip", ".db", ".sqlite", ".pyc"})
DEFAULT_ALLOWLIST_PATH = Path(__file__).resolve().with_name("secret_scan_allow.txt")


@dataclass(frozen=True)
class AllowEntry:
    """Single allowlist entry for a known false positive."""

    path: str
    snippet: str
    justification: str


@dataclass(frozen=True)
class ScanHit:
    """Single masker hit in a tracked file."""

    path: str
    line_no: int | None
    count: int
    reason: str = ""


@dataclass(frozen=True)
class ScanResult:
    """Structured result from scanning a git repository."""

    unallowed_hits: list[ScanHit] = field(default_factory=list)
    allowed_hits: list[ScanHit] = field(default_factory=list)
    stale_entries: list[AllowEntry] = field(default_factory=list)


def load_allowlist(path: Path) -> list[AllowEntry]:
    """Load tab-separated allowlist entries, ignoring blank lines and ``#`` comments."""
    if not path.is_file():
        return []
    entries: list[AllowEntry] = []
    for line_no, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        parts = raw.split("\t", 2)
        if len(parts) != 3:
            raise ValueError(
                f"Invalid allowlist entry at {path}:{line_no}: expected 3 tab-separated fields"
            )
        rel_path, snippet, justification = (p.strip() for p in parts)
        if not rel_path or not snippet or not justification:
            raise ValueError(
                f"Invalid allowlist entry at {path}:{line_no}: fields must be non-empty"
            )
        entries.append(AllowEntry(path=rel_path, snippet=snippet, justification=justification))
    return entries


def scan_repo(
    repo_root: Path = Path("."),
    *,
    allowlist_path: Path | None = None,
) -> ScanResult:
    """Scan git-tracked files using ``safety.masker.mask_text`` against an allowlist."""
    allow_file = allowlist_path if allowlist_path is not None else DEFAULT_ALLOWLIST_PATH
    allowlist = load_allowlist(allow_file)
    matched_entry_indices: set[int] = set()

    proc = subprocess.run(
        ["git", "ls-files"],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        check=True,
    )
    unallowed_hits: list[ScanHit] = []
    allowed_hits: list[ScanHit] = []

    for rel in sorted(line.strip() for line in proc.stdout.splitlines() if line.strip()):
        if rel.startswith(_ALLOWED_PREFIXES):
            continue
        p = repo_root / rel
        if not p.is_file() or p.suffix.lower() in _SKIP_SUFFIXES:
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue

        line_hit_total = 0
        for line_no, line in enumerate(text.splitlines(), start=1):
            _, count = mask_text(line, MaskSession())
            if count <= 0:
                continue
            line_hit_total += count
            matched_idx = [
                idx
                for idx, entry in enumerate(allowlist)
                if entry.path == rel and entry.snippet in line
            ]
            if matched_idx:
                matched_entry_indices.update(matched_idx)
                allowed_hits.append(ScanHit(path=rel, line_no=line_no, count=count))
            else:
                unallowed_hits.append(ScanHit(path=rel, line_no=line_no, count=count))

        # Catch multi-line secrets (e.g., PEM private key blocks) not seen line-by-line.
        _, full_count = mask_text(text, MaskSession())
        if full_count > line_hit_total:
            unallowed_hits.append(
                ScanHit(
                    path=rel,
                    line_no=None,
                    count=full_count - line_hit_total,
                    reason="multi-line secret pattern",
                )
            )

    stale_entries = [
        entry for idx, entry in enumerate(allowlist) if idx not in matched_entry_indices
    ]
    return ScanResult(
        unallowed_hits=unallowed_hits,
        allowed_hits=allowed_hits,
        stale_entries=stale_entries,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Scan git-tracked files for secret patterns.")
    parser.add_argument("--repo-root", type=Path, default=Path("."))
    parser.add_argument("--allowlist", type=Path, default=DEFAULT_ALLOWLIST_PATH)
    args = parser.parse_args(argv)

    result = scan_repo(args.repo_root, allowlist_path=args.allowlist)

    if result.stale_entries:
        print(f"secret_scan: WARN ({len(result.stale_entries)} stale allowlist entr{'y' if len(result.stale_entries) == 1 else 'ies'})")
        for entry in result.stale_entries:
            print(f"  - stale: {entry.path} | {entry.snippet}")

    if not result.unallowed_hits:
        print(
            f"secret_scan: PASS (0 unallowed hits; {len(result.allowed_hits)} allowlisted hit(s))"
        )
        return 0

    print(f"secret_scan: FAIL ({len(result.unallowed_hits)} unallowed hit(s))")
    for hit in result.unallowed_hits:
        loc = f"{hit.path}:{hit.line_no}" if hit.line_no is not None else hit.path
        suffix = f" ({hit.reason})" if hit.reason else ""
        print(f"  - {loc}: {hit.count} hit(s){suffix}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
