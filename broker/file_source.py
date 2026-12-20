"""Read-only local filesystem source confined to a single root directory."""

from __future__ import annotations

import os
import stat
from pathlib import Path

from broker.sources import (
    BlockedOperation,
    Clock,
    RetrievalResult,
    default_utc_clock,
)

_CONTEXT_LINES = 2
_MAX_SEARCH_SCAN_BYTES = 10 * 1024 * 1024


class FileReadOnlySource:
    """Strictly read-only access to regular files confined under ``root``."""

    def __init__(
        self,
        root: str | Path,
        *,
        name: str = "files",
        max_bytes: int = 65_536,
        max_list_entries: int = 200,
        max_search_hits: int = 100,
        mark_escaping_symlinks: bool = False,
        clock: Clock | None = None,
    ) -> None:
        self._root = Path(root).resolve(strict=True)
        if not self._root.is_dir():
            raise ValueError(f"root is not a directory: {root}")
        self._name = name
        self._max_bytes = max_bytes
        self._max_list_entries = max_list_entries
        self._max_search_hits = max_search_hits
        self._mark_escaping_symlinks = mark_escaping_symlinks
        self._clock: Clock = clock or default_utc_clock

    def _resolve_safe(self, rel_path: str, *, allow_root: bool) -> Path:
        if "\x00" in rel_path:
            raise BlockedOperation("Null byte in path is not allowed")
        if rel_path == "":
            if allow_root:
                return self._root
            raise BlockedOperation("File path must not be empty")
        if rel_path.startswith(("/", "\\")) or Path(rel_path).is_absolute():
            raise BlockedOperation(f"Absolute path is not allowed: {rel_path}")
        if ".." in Path(rel_path).parts:
            raise BlockedOperation(f"Parent traversal is not allowed: {rel_path}")

        candidate = (self._root / rel_path).resolve(strict=False)
        if not candidate.is_relative_to(self._root):
            raise BlockedOperation(f"Path escapes source root: {rel_path}")
        return candidate

    def _require_regular_file(self, target: Path, rel_path: str) -> None:
        st = os.stat(target)
        if not stat.S_ISREG(st.st_mode):
            raise BlockedOperation(
                f"Only regular files may be read: {rel_path}"
            )

    def _rel_display(self, target: Path) -> str:
        rel = target.relative_to(self._root)
        return "." if str(rel) == "." else rel.as_posix()

    def list(self, path: str = "") -> RetrievalResult:
        """List directory entries strictly within ``root``."""
        target = self._resolve_safe(path, allow_root=True)
        if not target.is_dir():
            raise BlockedOperation(f"Not a directory: {path or '.'}")

        entries: list[str] = []
        for child in sorted(target.iterdir(), key=lambda p: p.name):
            try:
                resolved = child.resolve(strict=True)
            except OSError:
                if self._mark_escaping_symlinks and child.is_symlink():
                    entries.append(f"{child.name} [escaping symlink: not followed]")
                continue
            if not resolved.is_relative_to(self._root):
                if self._mark_escaping_symlinks and child.is_symlink():
                    entries.append(f"{child.name} [escaping symlink: not followed]")
                continue
            try:
                st = os.stat(resolved)
            except OSError:
                continue
            if stat.S_ISDIR(st.st_mode):
                entries.append(f"{child.name}/")
            elif stat.S_ISREG(st.st_mode):
                entries.append(child.name)

        truncated = len(entries) > self._max_list_entries
        shown = entries[: self._max_list_entries]
        rel = self._rel_display(target)
        ref = f"{rel} [entries 0..{len(shown)}]"
        return RetrievalResult(
            source_name=self._name,
            reference=ref,
            content="\n".join(shown),
            truncated=truncated,
            retrieved_at=self._clock(),
        )

    def read(
        self,
        path: str,
        offset: int = 0,
        max_bytes: int | None = None,
    ) -> RetrievalResult:
        """Read a byte slice of a regular file within ``root``."""
        if offset < 0:
            raise BlockedOperation("offset must be >= 0")
        limit = self._max_bytes if max_bytes is None else min(max_bytes, self._max_bytes)
        if limit < 0:
            raise BlockedOperation("max_bytes must be >= 0")

        target = self._resolve_safe(path, allow_root=False)
        self._require_regular_file(target, path)

        with open(target, "rb") as fh:
            fh.seek(offset)
            raw = fh.read(limit + 1)

        truncated = len(raw) > limit
        chunk = raw[:limit]
        text = chunk.decode("utf-8", errors="replace")
        end_byte = offset + len(chunk)
        rel = self._rel_display(target)
        return RetrievalResult(
            source_name=self._name,
            reference=f"{rel} [bytes {offset}..{end_byte}]",
            content=text,
            truncated=truncated,
            retrieved_at=self._clock(),
        )

    def _iter_regular_files(self, base: Path) -> list[Path]:
        if base.is_file():
            try:
                if stat.S_ISREG(os.stat(base).st_mode):
                    return [base]
            except OSError:
                return []
            return []

        files: list[Path] = []
        for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
            dirnames.sort()
            filenames.sort()
            # Prune symlinked directories or anything escaping root.
            safe_dirs: list[str] = []
            for dname in dirnames:
                dpath = Path(dirpath) / dname
                if dpath.is_symlink():
                    continue
                if dpath.resolve(strict=False).is_relative_to(self._root):
                    safe_dirs.append(dname)
            dirnames[:] = safe_dirs

            for fname in filenames:
                fpath = Path(dirpath) / fname
                try:
                    resolved = fpath.resolve(strict=True)
                    if not resolved.is_relative_to(self._root):
                        continue
                    if stat.S_ISREG(os.stat(resolved).st_mode):
                        files.append(resolved)
                except OSError:
                    continue
        return files

    def search(
        self,
        query: str | list[str],
        path: str = "",
    ) -> RetrievalResult:
        """Literal, case-insensitive search returning line numbers and 2 context lines."""
        terms = [query] if isinstance(query, str) else list(query)
        lower_terms = [t.lower() for t in terms if t]
        if not lower_terms:
            raise ValueError("search query must contain at least one non-empty term")

        target = self._resolve_safe(path, allow_root=True)
        files = self._iter_regular_files(target)

        sections: list[str] = []
        hits = 0
        truncated = False
        min_line: int | None = None
        max_line: int | None = None

        scan_limit = max(self._max_bytes, _MAX_SEARCH_SCAN_BYTES)
        for fpath in files:
            if truncated:
                break
            try:
                with open(fpath, "rb") as fh:
                    raw = fh.read(scan_limit + 1)
            except OSError:
                continue
            file_truncated = len(raw) > scan_limit
            if file_truncated:
                truncated = True
                raw = raw[:scan_limit]
            lines = raw.decode("utf-8", errors="replace").splitlines()
            rel = self._rel_display(fpath)

            match_indices = [
                idx
                for idx, line in enumerate(lines)
                if any(term in line.lower() for term in lower_terms)
            ]
            if not match_indices:
                continue

            for idx in match_indices:
                if hits >= self._max_search_hits:
                    truncated = True
                    break
                hits += 1
                start_idx = max(0, idx - _CONTEXT_LINES)
                end_idx = min(len(lines), idx + _CONTEXT_LINES + 1)
                first_no = start_idx + 1
                last_no = end_idx
                min_line = first_no if min_line is None else min(min_line, first_no)
                max_line = last_no if max_line is None else max(max_line, last_no)

                block = [f"--- {rel} [lines {first_no}-{last_no}] ---"]
                for cur in range(start_idx, end_idx):
                    marker = ">" if cur == idx else " "
                    block.append(f"{cur + 1}{marker} {lines[cur]}")
                sections.append("\n".join(block))

        content = "\n".join(sections)
        raw_out = content.encode("utf-8")
        if len(raw_out) > self._max_bytes:
            content = raw_out[: self._max_bytes].decode("utf-8", errors="replace")
            truncated = True

        rel_root = self._rel_display(target)
        if min_line is not None and max_line is not None:
            ref = f"{rel_root} [lines {min_line}-{max_line}]"
        else:
            ref = f"{rel_root} [lines 0-0]"

        return RetrievalResult(
            source_name=self._name,
            reference=ref,
            content=content,
            truncated=truncated,
            retrieved_at=self._clock(),
        )
