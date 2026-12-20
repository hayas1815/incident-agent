"""Deterministic helpers for generating realistic GCP-style incident bundles."""

from __future__ import annotations

import json
import os
import random
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable


@dataclass(frozen=True)
class ScenarioSpec:
    """Declarative specification for one deterministic synthetic incident bundle."""

    scenario_id: str
    split: str  # "dev" or "held-out"
    failure_class: str
    default_seed: int
    default_variant: str
    builder: Callable[[Path, int, str], None]


def make_rng(seed: int) -> random.Random:
    """Return a local seeded PRNG (never uses global random state)."""
    return random.Random(seed)


def write_text(root: Path, rel_path: str, content: str) -> Path:
    target = root / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return target


def write_json(root: Path, rel_path: str, data: object) -> Path:
    return write_text(
        root,
        rel_path,
        json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
    )


def write_jsonl(root: Path, rel_path: str, records: list[dict[str, object]]) -> Path:
    body = "\n".join(
        json.dumps(rec, sort_keys=True, ensure_ascii=False) for rec in records
    )
    return write_text(root, rel_path, body + "\n")


def init_deterministic_git_repo(
    repo_dir: Path,
    commits: list[tuple[str, str, dict[str, str]]],
    *,
    author_name: str = "Platform Bot",
    author_email: str = "platform-bot@example.iam.gserviceaccount.com",
) -> list[str]:
    """Create a real local git repository with deterministic SHAs.

    Each entry in ``commits`` is ``(iso_date, commit_message, {rel_path: content})``.
    """
    repo_dir.mkdir(parents=True, exist_ok=True)
    base_env = {
        "PATH": os.environ.get("PATH", "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"),
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_SYSTEM": "/dev/null",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_AUTHOR_NAME": author_name,
        "GIT_AUTHOR_EMAIL": author_email,
        "GIT_COMMITTER_NAME": author_name,
        "GIT_COMMITTER_EMAIL": author_email,
    }

    def _git(args: list[str], extra_env: dict[str, str] | None = None) -> str:
        env = dict(base_env)
        if extra_env:
            env.update(extra_env)
        res = subprocess.run(
            ["git", "-c", "core.autocrlf=false", "-c", "commit.gpgsign=false", *args],
            cwd=repo_dir,
            env=env,
            check=True,
            capture_output=True,
            text=True,
        )
        return res.stdout.strip()

    _git(["init", "-b", "main"])
    shas: list[str] = []
    for iso_date, message, files in commits:
        for rel_path in sorted(files):
            write_text(repo_dir, rel_path, files[rel_path])
        _git(["add", "--", *sorted(files)])
        _git(
            ["commit", "-m", message],
            extra_env={
                "GIT_AUTHOR_DATE": iso_date,
                "GIT_COMMITTER_DATE": iso_date,
            },
        )
        shas.append(_git(["rev-parse", "HEAD"]))
    return shas
