"""Tests for tests/tools/secret_scan.py and its false-positive allowlist."""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests.tools.secret_scan import main as secret_scan_main, scan_repo


def _init_repo(repo_dir: Path) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=str(repo_dir), check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(repo_dir), check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(repo_dir), check=True)


def _track_file(repo_dir: Path, rel: str, content: str) -> None:
    fp = repo_dir / rel
    fp.parent.mkdir(parents=True, exist_ok=True)
    fp.write_text(content, encoding="utf-8")
    subprocess.run(["git", "add", rel], cwd=str(repo_dir), check=True)


def test_secret_scan_fails_on_fake_akia_key(tmp_path: Path, capsys) -> None:
    repo = tmp_path / "repo"
    _init_repo(repo)
    fake_key = "AKIA" + "IOSFODNN7EXAMPLE"
    _track_file(repo, "app/config.py", f'KEY = "{fake_key}"\n')
    allow = tmp_path / "allow.txt"
    allow.write_text("", encoding="utf-8")

    result = scan_repo(repo, allowlist_path=allow)
    assert len(result.unallowed_hits) == 1
    assert result.unallowed_hits[0].path == "app/config.py"
    assert result.unallowed_hits[0].line_no == 1

    rc = secret_scan_main(["--repo-root", str(repo), "--allowlist", str(allow)])
    out = capsys.readouterr().out
    assert rc == 1
    assert "FAIL" in out
    assert fake_key not in out


def test_secret_scan_passes_on_allowlisted_line(tmp_path: Path, capsys) -> None:
    repo = tmp_path / "repo"
    _init_repo(repo)
    _track_file(repo, "app/client.py", "api_key: str | None = None\n")
    allow = tmp_path / "allow.txt"
    allow.write_text(
        "app/client.py\tapi_key: str | None\tType annotation only\n",
        encoding="utf-8",
    )

    result = scan_repo(repo, allowlist_path=allow)
    assert not result.unallowed_hits
    assert len(result.allowed_hits) == 1
    assert not result.stale_entries

    rc = secret_scan_main(["--repo-root", str(repo), "--allowlist", str(allow)])
    out = capsys.readouterr().out
    assert rc == 0
    assert "PASS" in out


def test_secret_scan_reports_stale_allowlist_entry(tmp_path: Path, capsys) -> None:
    repo = tmp_path / "repo"
    _init_repo(repo)
    _track_file(repo, "app/clean.py", "x = 1\n")
    allow = tmp_path / "allow.txt"
    allow.write_text(
        "app/clean.py\tapi_key: str | None\tNo longer present\n",
        encoding="utf-8",
    )

    result = scan_repo(repo, allowlist_path=allow)
    assert not result.unallowed_hits
    assert len(result.stale_entries) == 1
    assert result.stale_entries[0].path == "app/clean.py"

    rc = secret_scan_main(["--repo-root", str(repo), "--allowlist", str(allow)])
    out = capsys.readouterr().out
    assert rc == 0
    assert "stale" in out.lower()
    assert "app/clean.py" in out
