"""Hardened read-only local git repository source.

This is the ONLY module in ``broker/`` permitted to import ``subprocess``.
All git invocations use an explicit argument list (``shell=False``), a
cleared environment, global config isolation, strict subcommand and flag
allowlists, session isolation, process-group kill on timeout/cap, and raw
output (masking happens in Step 4).

Windows notes (``os.name == "nt"`` branches only; POSIX path unchanged):
- ``GIT_CONFIG_GLOBAL`` maps to ``os.devnull`` (``NUL``) instead of ``/dev/null``.
- ``core.hooksPath=/dev/null`` is passed unchanged (Git for Windows ignores it).
- Process termination uses ``proc.kill()`` when ``os.killpg`` is unavailable.
- Threaded pipe draining is used instead of non-blocking ``selectors``.
"""

from __future__ import annotations

import os
import re
import selectors
import signal
import subprocess
import threading
import time
from pathlib import Path

from broker.sources import (
    BlockedOperation,
    Clock,
    GitSourceError,
    RetrievalResult,
    default_utc_clock,
)

_ALLOWED_FLAGS: dict[str, frozenset[str]] = {
    "log": frozenset({"--oneline", "--stat", "--name-only", "-p", "--no-merges"}),
    "show": frozenset({"--stat", "--name-only", "--oneline"}),
    "diff": frozenset({"--stat", "--name-only"}),
    "blame": frozenset({"--line-porcelain", "-w"}),
    "ls-tree": frozenset({"--name-only", "-r"}),
    "cat-file": frozenset(),
    "rev-parse": frozenset(),
}

_SINGLE_REV_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/^~@{}]{0,127}$")
_DATE_RE = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}"
    r"(?:[T ][0-9]{2}:[0-9]{2}(?::[0-9]{2})?(?:Z|[+-][0-9]{2}:[0-9]{2})?)?$"
)
_HARDENED_PATH = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"


class GitReadOnlySource:
    """Strictly read-only git source confined to a repository under ``root``."""

    supports_git_ops: bool = True

    def __init__(
        self,
        repo_path: str | Path,
        *,
        root: str | Path,
        name: str = "git",
        max_bytes: int = 65_536,
        max_stderr_bytes: int = 8_192,
        max_commits: int = 50,
        timeout_seconds: float = 5.0,
        trust_exact_repo_path: bool = False,
        git_bin: str = "git",
        clock: Clock | None = None,
    ) -> None:
        self._root = Path(root).resolve(strict=True)
        self._repo = Path(repo_path).resolve(strict=False)
        if not self._repo.is_relative_to(self._root):
            raise BlockedOperation(f"Repository path escapes root: {repo_path}")
        self._name = name
        self._max_bytes = max_bytes
        self._max_stderr_bytes = max_stderr_bytes
        self._max_commits = max_commits
        self._timeout_seconds = timeout_seconds
        self._trust_exact_repo_path = trust_exact_repo_path
        self._git_bin = git_bin
        self._clock: Clock = clock or default_utc_clock
        self._cached_version: str | None = None

    def _validate_repo_dir(self) -> None:
        if not self._repo.is_dir():
            raise GitSourceError(f"Not a git repository directory: {self._repo}")
        dot_git = self._repo / ".git"
        if dot_git.is_symlink() or (dot_git.exists() and not dot_git.is_dir()):
            raise BlockedOperation(
                "Redirected or symlinked .git file is not permitted"
            )
        if dot_git.is_dir():
            return
        is_bare = (
            (self._repo / "HEAD").is_file()
            and (self._repo / "objects").is_dir()
            and (self._repo / "refs").is_dir()
        )
        if not is_bare:
            raise GitSourceError(f"Not a valid git repository: {self._repo}")

    def _validate_single_rev(self, rev: str) -> str:
        if not rev or rev.startswith("-") or "\x00" in rev or ".." in rev:
            raise BlockedOperation(f"Invalid git revision: {rev!r}")
        if not _SINGLE_REV_RE.match(rev):
            raise BlockedOperation(f"Invalid git revision syntax: {rev!r}")
        return rev

    def _validate_rel_path(self, rel_path: str, *, allow_empty: bool) -> str:
        if "\x00" in rel_path:
            raise BlockedOperation("Null byte in pathspec is not allowed")
        if rel_path == "":
            if allow_empty:
                return ""
            raise BlockedOperation("Pathspec must not be empty")
        if rel_path.startswith("-") or rel_path.startswith(("/", "\\")):
            raise BlockedOperation(f"Pathspec must be relative and not start with '-': {rel_path}")
        path_obj = Path(rel_path)
        if path_obj.is_absolute() or ".." in path_obj.parts:
            raise BlockedOperation(f"Pathspec escapes repository: {rel_path}")
        candidate = (self._repo / path_obj).resolve(strict=False)
        if not candidate.is_relative_to(self._repo):
            raise BlockedOperation(f"Pathspec symlink escapes repository: {rel_path}")
        return rel_path

    def _validate_rev_or_spec(self, spec: str) -> tuple[str, str | None]:
        if ":" in spec:
            rev_part, path_part = spec.split(":", 1)
            self._validate_single_rev(rev_part)
            self._validate_rel_path(path_part, allow_empty=False)
            return rev_part, path_part
        self._validate_single_rev(spec)
        return spec, None

    def _validate_diff_target(self, target: str) -> tuple[list[str], str | None]:
        if "..." in target:
            left, right = target.split("...", 1)
            self._validate_single_rev(left)
            self._validate_single_rev(right)
            return [f"{left}...{right}"], left
        if ".." in target:
            left, right = target.split("..", 1)
            self._validate_single_rev(left)
            self._validate_single_rev(right)
            return [f"{left}..{right}"], right
        self._validate_single_rev(target)
        return [target], target

    def _validate_flags(self, op: str, flags: list[str] | None) -> list[str]:
        if not flags:
            return []
        allowed = _ALLOWED_FLAGS[op]
        out: list[str] = []
        for flag in flags:
            if flag not in allowed:
                raise BlockedOperation(f"Disallowed flag {flag!r} for git {op}")
            out.append(flag)
        return out

    def _validate_date(self, label: str, value: str | None) -> str | None:
        if value is None:
            return None
        if not _DATE_RE.match(value):
            raise BlockedOperation(f"Invalid {label} date format: {value!r}")
        return value

    def _validate_author(self, author: str | None) -> str | None:
        if author is None:
            return None
        if (
            not author
            or author.startswith("-")
            or "\x00" in author
            or "\n" in author
            or "\r" in author
            or len(author) > 128
        ):
            raise BlockedOperation("Invalid git author search text")
        return author

    def _build_env(self) -> dict[str, str]:
        if os.name == "nt":
            return {
                "PATH": os.environ.get(
                    "PATH",
                    r"C:\Program Files\Git\cmd;C:\Program Files\Git\bin;C:\Windows\System32",
                ),
                "SYSTEMROOT": os.environ.get("SYSTEMROOT", r"C:\Windows"),
                "COMSPEC": os.environ.get("COMSPEC", r"C:\Windows\System32\cmd.exe"),
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_OPTIONAL_LOCKS": "0",
                "GIT_TERMINAL_PROMPT": "0",
                "GIT_NO_REPLACE_OBJECTS": "1",
            }
        return {
            "PATH": _HARDENED_PATH,
            "HOME": "/nonexistent-incident-agent-home",
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_NO_REPLACE_OBJECTS": "1",
        }

    def _kill_process_group(self, proc: subprocess.Popen[bytes]) -> None:
        if hasattr(os, "killpg"):
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                try:
                    proc.kill()
                except OSError:
                    pass
        else:
            try:
                proc.kill()
            except OSError:
                pass
        try:
            proc.wait(timeout=2.0)
        except Exception:
            pass

    def _spawn_and_collect_windows(
        self,
        proc: subprocess.Popen[bytes],
        *,
        max_bytes: int,
    ) -> tuple[bytes, bytes, int, bool]:
        assert proc.stdout is not None and proc.stderr is not None
        out_chunks: list[bytes] = []
        err_chunks: list[bytes] = []
        out_len = 0
        err_len = 0
        truncated = False
        lock = threading.Lock()
        deadline = time.monotonic() + self._timeout_seconds

        def _read_out() -> None:
            nonlocal out_len, truncated
            assert proc.stdout is not None
            try:
                while True:
                    chunk = proc.stdout.read(8192)
                    if not chunk:
                        break
                    with lock:
                        if out_len + len(chunk) > max_bytes:
                            keep = max(0, max_bytes - out_len)
                            if keep:
                                out_chunks.append(chunk[:keep])
                                out_len += keep
                            truncated = True
                            break
                        out_chunks.append(chunk)
                        out_len += len(chunk)
            except (ValueError, OSError):
                pass

        def _read_err() -> None:
            nonlocal err_len
            assert proc.stderr is not None
            try:
                while True:
                    chunk = proc.stderr.read(8192)
                    if not chunk:
                        break
                    with lock:
                        if err_len < self._max_stderr_bytes:
                            keep_err = min(len(chunk), self._max_stderr_bytes - err_len)
                            err_chunks.append(chunk[:keep_err])
                            err_len += keep_err
            except (ValueError, OSError):
                pass

        t_out = threading.Thread(target=_read_out, daemon=True)
        t_err = threading.Thread(target=_read_err, daemon=True)
        t_out.start()
        t_err.start()

        try:
            while t_out.is_alive() or t_err.is_alive():
                if truncated:
                    self._kill_process_group(proc)
                    with lock:
                        return b"".join(out_chunks), b"".join(err_chunks), 0, True
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._kill_process_group(proc)
                    raise GitSourceError(
                        f"Git command timed out after {self._timeout_seconds}s"
                    )
                t_out.join(timeout=min(max(remaining, 0.01), 0.1))
                if truncated:
                    self._kill_process_group(proc)
                    with lock:
                        return b"".join(out_chunks), b"".join(err_chunks), 0, True
                t_err.join(timeout=0.01)

            if truncated:
                self._kill_process_group(proc)
                with lock:
                    return b"".join(out_chunks), b"".join(err_chunks), 0, True

            remaining = max(0.1, deadline - time.monotonic())
            rc = proc.wait(timeout=remaining)
            return b"".join(out_chunks), b"".join(err_chunks), rc, truncated
        except subprocess.TimeoutExpired as exc:
            self._kill_process_group(proc)
            raise GitSourceError(
                f"Git command timed out after {self._timeout_seconds}s"
            ) from exc
        finally:
            for stream in (proc.stdout, proc.stderr):
                try:
                    stream.close()
                except OSError:
                    pass
            if proc.poll() is None:
                self._kill_process_group(proc)

    def _spawn_and_collect(
        self,
        cmd: list[str],
        *,
        cwd: Path | None,
        max_bytes: int,
    ) -> tuple[bytes, bytes, int, bool]:
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=str(cwd) if cwd is not None else None,
                env=self._build_env(),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=True,
                shell=False,
            )
        except OSError as exc:
            raise GitSourceError(
                f"Unable to execute git binary '{self._git_bin}': {exc}"
            ) from exc

        if os.name == "nt":
            return self._spawn_and_collect_windows(proc, max_bytes=max_bytes)

        assert proc.stdout is not None and proc.stderr is not None
        os.set_blocking(proc.stdout.fileno(), False)
        os.set_blocking(proc.stderr.fileno(), False)

        selector = selectors.DefaultSelector()
        selector.register(proc.stdout, selectors.EVENT_READ, data="stdout")
        selector.register(proc.stderr, selectors.EVENT_READ, data="stderr")

        out_chunks: list[bytes] = []
        err_chunks: list[bytes] = []
        out_len = 0
        err_len = 0
        truncated = False
        deadline = time.monotonic() + self._timeout_seconds

        try:
            while selector.get_map():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._kill_process_group(proc)
                    raise GitSourceError(
                        f"Git command timed out after {self._timeout_seconds}s"
                    )
                events = selector.select(timeout=min(remaining, 0.2))
                for key, _ in events:
                    stream = key.fileobj
                    chunk = stream.read(8192)
                    if not chunk:
                        selector.unregister(stream)
                        continue
                    if key.data == "stdout":
                        if out_len + len(chunk) > max_bytes:
                            keep = max(0, max_bytes - out_len)
                            if keep:
                                out_chunks.append(chunk[:keep])
                                out_len += keep
                            truncated = True
                            self._kill_process_group(proc)
                            return (
                                b"".join(out_chunks),
                                b"".join(err_chunks),
                                0,
                                True,
                            )
                        out_chunks.append(chunk)
                        out_len += len(chunk)
                    else:
                        if err_len < self._max_stderr_bytes:
                            keep_err = min(len(chunk), self._max_stderr_bytes - err_len)
                            err_chunks.append(chunk[:keep_err])
                            err_len += keep_err

            rc = proc.wait(timeout=max(0.1, deadline - time.monotonic()))
            return b"".join(out_chunks), b"".join(err_chunks), rc, truncated
        except subprocess.TimeoutExpired as exc:
            self._kill_process_group(proc)
            raise GitSourceError(
                f"Git command timed out after {self._timeout_seconds}s"
            ) from exc
        finally:
            selector.close()
            for stream in (proc.stdout, proc.stderr):
                try:
                    stream.close()
                except OSError:
                    pass
            if proc.poll() is None:
                self._kill_process_group(proc)

    def _run_git(
        self,
        subcmd_args: list[str],
        *,
        max_bytes: int | None = None,
    ) -> tuple[str, bool]:
        self._validate_repo_dir()
        cap = self._max_bytes if max_bytes is None else min(max_bytes, self._max_bytes)

        prefix = [
            self._git_bin,
            "--no-pager",
            "-c",
            "core.fsmonitor=false",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "protocol.ext.allow=never",
            "-c",
            "core.pager=cat",
            "-c",
            "diff.external=",
            "-c",
            "log.showSignature=false",
            "-c",
            "filter.lfs.process=",
        ]
        if self._trust_exact_repo_path:
            prefix.extend(["-c", f"safe.directory={self._repo}"])

        stdout_bytes, stderr_bytes, rc, truncated = self._spawn_and_collect(
            prefix + subcmd_args,
            cwd=self._repo,
            max_bytes=cap,
        )
        if rc != 0 and not truncated:
            err_msg = stderr_bytes.decode("utf-8", errors="replace").strip()
            if "dubious ownership" in err_msg.lower():
                raise GitSourceError(
                    "Git reported dubious ownership for repository; fix ownership "
                    "or set trust_exact_repo_path=True for this exact path"
                )
            raise GitSourceError(f"Git command failed ({rc}): {err_msg or 'unknown error'}")

        return stdout_bytes.decode("utf-8", errors="replace"), truncated

    @property
    def git_version(self) -> str:
        """Return and cache ``git --version`` output."""
        if self._cached_version is None:
            out, err, rc, _ = self._spawn_and_collect(
                [self._git_bin, "--version"],
                cwd=None,
                max_bytes=1024,
            )
            if rc != 0:
                msg = err.decode("utf-8", errors="replace").strip()
                raise GitSourceError(f"git --version failed: {msg}")
            self._cached_version = out.decode("utf-8", errors="replace").strip()
        return self._cached_version

    def _resolve_sha(self, rev: str) -> str:
        out, _ = self._run_git(["rev-parse", "--verify", rev], max_bytes=256)
        return out.strip()

    def _format_ref(self, normalized_args: list[str], sha: str | None) -> str:
        cmd_str = "git " + " ".join(normalized_args)
        if sha:
            return f"{cmd_str} @ {sha}"
        return cmd_str

    def list(
        self,
        path: str = "",
        *,
        op: str = "ls-tree",
        rev: str = "HEAD",
        flags: list[str] | None = None,
        limit: int | None = None,
        since: str | None = None,
        until: str | None = None,
    ) -> RetrievalResult:
        """List repository tree entries (``ls-tree``) or commits (``log``)."""
        if op not in ("ls-tree", "log"):
            raise BlockedOperation(f"Disallowed git op for list: {op}")

        self._validate_single_rev(rev)
        clean_path = self._validate_rel_path(path, allow_empty=True)
        clean_flags = self._validate_flags(op, flags)
        sha = self._resolve_sha(rev)

        if op == "ls-tree":
            args = ["ls-tree", *clean_flags, rev]
            if clean_path:
                args.extend(["--", clean_path])
            content, truncated = self._run_git(args)
            return RetrievalResult(
                source_name=self._name,
                reference=self._format_ref(args, sha),
                content=content,
                truncated=truncated,
                retrieved_at=self._clock(),
            )

        effective_limit = self._max_commits if limit is None else min(limit, self._max_commits)
        args = ["log", "--no-ext-diff", "--no-textconv", f"-n{effective_limit}", *clean_flags]
        if since_val := self._validate_date("since", since):
            args.append(f"--since={since_val}")
        if until_val := self._validate_date("until", until):
            args.append(f"--until={until_val}")
        args.append(rev)
        if clean_path:
            args.extend(["--", clean_path])
        content, truncated = self._run_git(args)
        return RetrievalResult(
            source_name=self._name,
            reference=self._format_ref(args, sha),
            content=content,
            truncated=truncated,
            retrieved_at=self._clock(),
        )

    def read(
        self,
        path: str,
        offset: int = 0,
        max_bytes: int | None = None,
        *,
        op: str = "cat-file",
        rev: str = "HEAD",
        flags: list[str] | None = None,
    ) -> RetrievalResult:
        """Read blob, commit show, diff, blame, or resolved revision."""
        if offset < 0:
            raise BlockedOperation("offset must be >= 0")
        limit = self._max_bytes if max_bytes is None else min(max_bytes, self._max_bytes)
        if limit < 0:
            raise BlockedOperation("max_bytes must be >= 0")

        if op not in ("cat-file", "show", "diff", "blame", "rev-parse"):
            raise BlockedOperation(f"Disallowed git op for read: {op}")

        clean_flags = self._validate_flags(op, flags)
        sha: str | None = None

        if op == "cat-file":
            if ":" in path:
                rev_part, rel = self._validate_rev_or_spec(path)
                spec = f"{rev_part}:{rel}"
            else:
                self._validate_single_rev(rev)
                rel = self._validate_rel_path(path, allow_empty=False)
                rev_part = rev
                spec = f"{rev_part}:{rel}"
            sha = self._resolve_sha(rev_part)
            obj_type, _ = self._run_git(["cat-file", "-t", spec], max_bytes=128)
            if obj_type.strip() != "blob":
                raise BlockedOperation(
                    f"git cat-file only permits blobs, got {obj_type.strip()!r}"
                )
            args = ["cat-file", "-p", spec]
        elif op == "show":
            rev_part, _ = self._validate_rev_or_spec(path)
            sha = self._resolve_sha(rev_part)
            args = ["show", "--no-ext-diff", "--no-textconv", *clean_flags, path]
        elif op == "diff":
            diff_args, sha_target = self._validate_diff_target(path)
            if sha_target:
                sha = self._resolve_sha(sha_target)
            args = ["diff", "--no-ext-diff", "--no-textconv", *clean_flags, *diff_args]
        elif op == "blame":
            self._validate_single_rev(rev)
            rel = self._validate_rel_path(path, allow_empty=False)
            sha = self._resolve_sha(rev)
            args = ["blame", "--no-textconv", *clean_flags, rev, "--", rel]
        else:  # rev-parse
            self._validate_single_rev(path)
            args = ["rev-parse", "--verify", path]
            sha = self._resolve_sha(path)

        need_bytes = min(self._max_bytes, offset + limit + 1)
        content, git_truncated = self._run_git(args, max_bytes=need_bytes)
        raw = content.encode("utf-8")
        sliced = raw[offset : offset + limit]
        page_truncated = git_truncated or (len(raw) > offset + limit)

        return RetrievalResult(
            source_name=self._name,
            reference=self._format_ref(args, sha),
            content=sliced.decode("utf-8", errors="replace"),
            truncated=page_truncated,
            retrieved_at=self._clock(),
        )

    def search(
        self,
        query: str | list[str],
        path: str = "",
        *,
        op: str = "log",
        rev: str = "HEAD",
        flags: list[str] | None = None,
        limit: int | None = None,
        since: str | None = None,
        until: str | None = None,
        author: str | None = None,
    ) -> RetrievalResult:
        """Search commit history literally (fixed-string grep)."""
        if op != "log":
            raise BlockedOperation(f"Disallowed git op for search: {op}")

        terms = [query] if isinstance(query, str) else list(query)
        clean_terms = [t for t in terms if t]
        if not clean_terms:
            raise ValueError("search query must contain at least one non-empty term")

        self._validate_single_rev(rev)
        clean_path = self._validate_rel_path(path, allow_empty=True)
        clean_flags = self._validate_flags("log", flags)
        sha = self._resolve_sha(rev)

        effective_limit = self._max_commits if limit is None else min(limit, self._max_commits)
        args = [
            "log",
            "--no-ext-diff",
            "--no-textconv",
            "--fixed-strings",
            f"-n{effective_limit}",
            *clean_flags,
        ]
        for term in clean_terms:
            if "\x00" in term or "\n" in term or "\r" in term:
                raise BlockedOperation("Invalid control character in git search term")
            args.append(f"--grep={term}")
        if author_val := self._validate_author(author):
            args.append(f"--author={author_val}")
        if since_val := self._validate_date("since", since):
            args.append(f"--since={since_val}")
        if until_val := self._validate_date("until", until):
            args.append(f"--until={until_val}")
        args.append(rev)
        if clean_path:
            args.extend(["--", clean_path])

        content, truncated = self._run_git(args)
        return RetrievalResult(
            source_name=self._name,
            reference=self._format_ref(args, sha),
            content=content,
            truncated=truncated,
            retrieved_at=self._clock(),
        )
