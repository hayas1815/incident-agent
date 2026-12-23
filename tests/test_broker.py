from __future__ import annotations

import ast
import json
import os
import sqlite3
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest

from broker.broker import ALLOWED_VERBS, ReadOnlyBroker
from broker.file_source import FileReadOnlySource
from broker.git_source import GitReadOnlySource
from broker.sources import BlockedOperation, BudgetExceeded, GitSourceError, RetrievalResult
from broker.sql_guard import validate_readonly_sql
from broker.sql_source import SqliteReadOnlySource
from safety.masker import MaskSession


def _fixed_clock() -> datetime:
    return datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)


class _SpySource:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple, dict]] = []

    def list(self, path: str = "") -> RetrievalResult:
        self.calls.append(("list", (), {"path": path}))
        return RetrievalResult(
            source_name="spy",
            reference=path or ".",
            content="a.txt",
            truncated=False,
            retrieved_at=_fixed_clock(),
        )

    def read(
        self,
        path: str,
        offset: int = 0,
        max_bytes: int | None = None,
    ) -> RetrievalResult:
        self.calls.append(("read", (), {"path": path, "offset": offset, "max_bytes": max_bytes}))
        return RetrievalResult(
            source_name="spy",
            reference=f"{path} [bytes {offset}..{offset + 5}]",
            content="hello",
            truncated=False,
            retrieved_at=_fixed_clock(),
        )

    def search(self, query: str | list[str], path: str = "") -> RetrievalResult:
        self.calls.append(("search", (), {"query": query, "path": path}))
        return RetrievalResult(
            source_name="spy",
            reference=path or ".",
            content="hit",
            truncated=False,
            retrieved_at=_fixed_clock(),
        )


@pytest.mark.parametrize(
    "bad_verb",
    ["write", "delete", "exec", "restart", "deploy", "grant", "move", "chmod", "patch"],
)
def test_disallowed_verbs_blocked_before_source_and_logged(bad_verb):
    spy = _SpySource()
    broker = ReadOnlyBroker({"spy": spy}, MaskSession(), clock=_fixed_clock)

    with pytest.raises(BlockedOperation):
        broker.call(bad_verb, "spy", path="a.txt")

    assert spy.calls == []
    log = broker.audit_log()
    assert len(log) == 1
    assert log[0].verb == bad_verb
    assert log[0].outcome == "blocked"
    assert log[0].timestamp == _fixed_clock()
    assert broker.blocked_count == 1
    assert broker.allowed_count == 0
    assert broker.tool_call_count == 0


def test_unknown_source_query_on_non_sql_and_extra_args_blocked():
    spy = _SpySource()
    broker = ReadOnlyBroker({"spy": spy}, MaskSession(), clock=_fixed_clock)

    with pytest.raises(BlockedOperation):
        broker.call("list", "missing")

    with pytest.raises(BlockedOperation):
        broker.call("query", "spy", sql="SELECT 1")

    with pytest.raises(BlockedOperation):
        broker.call("read", "spy", path="a.txt", mode="w")

    with pytest.raises(BlockedOperation):
        broker.call("read", "spy", path="a.txt", offset=True)

    with pytest.raises(BlockedOperation):
        broker.call("read", "spy", path="a.txt", offset=-1)

    with pytest.raises(BlockedOperation):
        broker.call("search", "spy", query=[123])

    assert spy.calls == []
    assert broker.blocked_count == 6
    assert all(entry.outcome == "blocked" for entry in broker.audit_log())


def test_tool_schemas_contain_only_read_verbs():
    broker = ReadOnlyBroker({}, MaskSession(), clock=_fixed_clock)
    schemas = broker.tool_schemas()
    names = {item["name"] for item in schemas}
    assert names == ALLOWED_VERBS
    forbidden = {"write", "delete", "exec", "restart", "deploy", "grant", "move", "apply"}
    assert names.isdisjoint(forbidden)


def test_audit_log_masks_secrets_and_tracks_counts():
    spy = _SpySource()
    broker = ReadOnlyBroker({"spy": spy}, MaskSession(), clock=_fixed_clock)
    fake_secret = "SuperSecretValue99"

    res = broker.call("search", "spy", query=f"password={fake_secret}")
    assert res.retrieved_at == _fixed_clock()

    with pytest.raises(BlockedOperation):
        broker.call("write", "spy", content=f"token={fake_secret}")

    log = broker.audit_log()
    assert len(log) == 2
    assert [e.seq for e in log] == [1, 2]
    for entry in log:
        assert fake_secret not in json.dumps(entry.arguments)
    assert broker.allowed_count == 1
    assert broker.blocked_count == 1
    assert broker.tool_call_count == 1


def test_broker_budget_limits():
    spy = _SpySource()
    broker = ReadOnlyBroker(
        {"spy": spy},
        MaskSession(),
        max_calls=1,
        max_bytes_per_call=10,
        clock=_fixed_clock,
    )

    with pytest.raises(BudgetExceeded):
        broker.call("read", "spy", path="a.txt", max_bytes=11)

    broker.call("read", "spy", path="a.txt", max_bytes=10)
    with pytest.raises(BudgetExceeded):
        broker.call("list", "spy")


def test_file_source_security_paging_search_and_immutability(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "secret.txt"
    outside.write_text("outside secret", encoding="utf-8")

    data_file = root / "app.log"
    content = (
        "line1 alpha\n"
        "line2 beta\n"
        "line3 target [a-z]+.* literal\n"
        "line4 gamma\n"
        "line5 delta\n"
        "line6 epsilon\n"
    )
    data_file.write_text(content, encoding="utf-8")
    before_bytes = data_file.read_bytes()
    before_mtime = data_file.stat().st_mtime_ns

    bad_utf8 = root / "bad.bin"
    bad_utf8.write_bytes(b"ok-\xff\xfe-end")

    link = root / "escape.txt"
    link.symlink_to(outside)

    src = FileReadOnlySource(root, name="logs", max_bytes=512, max_search_hits=5, clock=_fixed_clock)

    for bad_path in ("../secret.txt", str(outside), "escape.txt", "a\x00b"):
        with pytest.raises(BlockedOperation):
            src.read(bad_path)

    listed = src.list("")
    assert "app.log" in listed.content
    assert "escape.txt" not in listed.content
    assert listed.retrieved_at == _fixed_clock()

    page1 = src.read("app.log", offset=0, max_bytes=12)
    page2 = src.read("app.log", offset=12, max_bytes=12)
    assert page1.truncated is True
    assert page1.reference == "app.log [bytes 0..12]"
    assert page2.reference == "app.log [bytes 12..24]"
    assert page1.content + page2.content == content[:24]

    bad_res = src.read("bad.bin", offset=0, max_bytes=20)
    assert "\ufffd" in bad_res.content

    hit = src.search("[A-Z]+.*")
    assert "3>" in hit.content
    assert "1  line1 alpha" in hit.content
    assert "2  line2 beta" in hit.content
    assert "4  line4 gamma" in hit.content
    assert "5  line5 delta" in hit.content
    assert "6 " not in hit.content
    assert "lines 1-5" in hit.reference

    hit_list = src.search(["NO_MATCH", "epsilon"], path="app.log")
    assert "6>" in hit_list.content

    assert data_file.read_bytes() == before_bytes
    assert data_file.stat().st_mtime_ns == before_mtime


def test_file_source_rejects_fifo(tmp_path):
    if not hasattr(os, "mkfifo"):
        pytest.skip("mkfifo not available on this platform")
    fifo = tmp_path / "pipe.fifo"
    os.mkfifo(fifo)
    src = FileReadOnlySource(tmp_path, clock=_fixed_clock)
    with pytest.raises(BlockedOperation):
        src.read("pipe.fifo")


@pytest.mark.parametrize(
    "sql,dialect",
    [
        ("SELECT 1", None),
        ("SELECT a, b FROM t WHERE a = 1", None),
        ("WITH cte AS (SELECT 1 AS x) SELECT x FROM cte", None),
        ("SELECT 1 UNION SELECT 2", None),
        ("SELECT 1 INTERSECT SELECT 2", None),
        ("SELECT 1 EXCEPT SELECT 2", None),
        ("SELECT 1 UNION SELECT 2 UNION ALL SELECT 3", None),
        ("SELECT * FROM `proj.dataset.table` LIMIT 10", "bigquery"),
    ],
)
def test_sql_guard_accepts_readonly_queries(sql, dialect):
    assert validate_readonly_sql(sql, dialect=dialect)


@pytest.mark.parametrize(
    "sql,dialect",
    [
        ("", None),
        ("INSERT INTO t VALUES (1)", None),
        ("UPDATE t SET a = 1", None),
        ("DELETE FROM t WHERE a = 1", None),
        ("DROP TABLE t", None),
        ("ALTER TABLE t ADD COLUMN c INT", None),
        ("TRUNCATE TABLE t", None),
        ("MERGE INTO t USING s ON t.id = s.id WHEN MATCHED THEN DELETE", None),
        ("GRANT SELECT ON t TO user1", None),
        ("REVOKE SELECT ON t FROM user1", None),
        ("CREATE TABLE t (id INT)", None),
        ("CALL my_proc()", None),
        ("COPY t TO '/tmp/out.csv'", None),
        ("EXPORT DATA OPTIONS(uri='gs://b/p') AS SELECT 1", "bigquery"),
        ("SELECT * INTO new_t FROM t", None),
        ("SELECT * FROM t FOR UPDATE", None),
        ("SELECT * FROM t FOR SHARE", None),
        ("WITH d AS (DELETE FROM t RETURNING *) SELECT * FROM d", None),
        ("WITH u AS (UPDATE t SET a = 1 RETURNING *) SELECT * FROM u", None),
        ("WITH i AS (INSERT INTO t VALUES (1) RETURNING *) SELECT * FROM i", None),
        ("SELECT 1; DROP TABLE t", None),
        ("/* harmless */ DROP TABLE t", None),
        ("SELECT 1; -- comment\nDELETE FROM t", None),
        ("SELECT * FROM (((", None),
        ("PRAGMA writable_schema = ON", "sqlite"),
    ],
)
def test_sql_guard_rejects_unsafe_or_invalid_sql(sql, dialect):
    with pytest.raises(BlockedOperation):
        validate_readonly_sql(sql, dialect=dialect)


def test_sqlite_source_readonly_no_sidecar_files_and_row_cap(tmp_path):
    db_path = tmp_path / "incident.db"
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE events (id INTEGER PRIMARY KEY, msg TEXT)")
    conn.executemany(
        "INSERT INTO events (msg) VALUES (?)",
        [(f"evt-{i}",) for i in range(10)],
    )
    conn.commit()
    conn.close()

    before_files = set(p.name for p in tmp_path.iterdir())
    before_bytes = db_path.read_bytes()
    before_mtime = db_path.stat().st_mtime_ns

    src = SqliteReadOnlySource(db_path, max_rows=3, clock=_fixed_clock)
    tables = src.list()
    assert "events" in tables.content
    assert tables.retrieved_at == _fixed_clock()

    schema = src.read("events")
    assert "CREATE TABLE events" in schema.content

    rows = src.query("SELECT id, msg FROM events ORDER BY id")
    assert rows.truncated is True
    assert len(json.loads(rows.content)) == 3

    with pytest.raises(BlockedOperation):
        src.query("DELETE FROM events WHERE id = 1")

    # Direct write attempt on the read-only connection must also fail.
    ro_conn = src._connect_ro()
    try:
        with pytest.raises(sqlite3.OperationalError):
            ro_conn.execute("INSERT INTO events (msg) VALUES ('bad')")
    finally:
        ro_conn.close()

    after_files = set(p.name for p in tmp_path.iterdir())
    assert after_files == before_files
    assert db_path.read_bytes() == before_bytes
    assert db_path.stat().st_mtime_ns == before_mtime


def test_broker_static_safety_constraints():
    forbidden_modules = {"socket", "urllib", "http", "requests", "shutil"}
    broker_dir = Path(__file__).resolve().parent.parent / "broker"
    py_files = sorted(broker_dir.glob("*.py"))
    assert py_files

    for path in py_files:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    assert root not in forbidden_modules, f"{path.name}: {alias.name}"
                    if root == "subprocess":
                        assert path.name == "git_source.py", f"{path.name}: subprocess forbidden"
            elif isinstance(node, ast.ImportFrom) and node.module:
                root = node.module.split(".")[0]
                assert root not in forbidden_modules, f"{path.name}: {node.module}"
                if root == "subprocess":
                    assert path.name == "git_source.py", f"{path.name}: subprocess forbidden"
            elif isinstance(node, ast.Call):
                if (
                    isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "os"
                    and node.func.attr in {"remove", "rename"}
                ):
                    raise AssertionError(f"{path.name}: os.{node.func.attr} forbidden")
                if isinstance(node.func, ast.Name) and node.func.id == "open":
                    mode_arg = None
                    if len(node.args) >= 2:
                        mode_arg = node.args[1]
                    for kw in node.keywords:
                        if kw.arg == "mode":
                            mode_arg = kw.value
                    if isinstance(mode_arg, ast.Constant) and isinstance(mode_arg.value, str):
                        assert not any(
                            ch in mode_arg.value for ch in ("w", "a", "x", "+")
                        ), f"{path.name}: write mode {mode_arg.value!r} forbidden"
                for kw in node.keywords:
                    if kw.arg == "shell" and isinstance(kw.value, ast.Constant):
                        assert kw.value.value is not True, f"{path.name}: shell=True forbidden"


def _init_temp_repo(repo_dir: Path) -> tuple[str, str]:
    repo_dir.mkdir(parents=True, exist_ok=True)
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "Alice Example",
        "GIT_AUTHOR_EMAIL": "alice@example.com",
        "GIT_COMMITTER_NAME": "Alice Example",
        "GIT_COMMITTER_EMAIL": "alice@example.com",
    }

    def _run(*args: str) -> str:
        res = subprocess.run(
            ["git", *args],
            cwd=repo_dir,
            env=env,
            check=True,
            capture_output=True,
            text=True,
        )
        return res.stdout.strip()

    _run("init", "-b", "main")
    (repo_dir / "app.py").write_text("def hello():\n    return 'v1'\n", encoding="utf-8")
    (repo_dir / "notes.txt").write_text("initial note\n", encoding="utf-8")
    _run("add", ".")
    _run("commit", "-m", "initial commit")
    sha1 = _run("rev-parse", "HEAD")

    (repo_dir / "app.py").write_text("def hello():\n    return 'v2'\n", encoding="utf-8")
    _run("add", "app.py")
    _run("commit", "-m", "update hello to v2")
    sha2 = _run("rev-parse", "HEAD")
    return sha1, sha2


def _snapshot_tree(base: Path) -> dict[str, int]:
    snap: dict[str, int] = {}
    for p in sorted(base.rglob("*")):
        rel = p.relative_to(base).as_posix()
        snap[rel] = p.lstat().st_mtime_ns
    return snap


def test_git_source_operations_and_immutability(tmp_path):
    repo = tmp_path / "repo"
    sha1, sha2 = _init_temp_repo(repo)
    git_src = GitReadOnlySource(repo, root=tmp_path, name="git", clock=_fixed_clock)
    broker = ReadOnlyBroker({"git": git_src}, MaskSession(), clock=_fixed_clock)

    assert git_src.git_version.startswith("git version")
    assert git_src.git_version == git_src.git_version

    dot_git = repo / ".git"
    before_snap = _snapshot_tree(dot_git)
    before_head = subprocess.run(
        ["git", "--no-optional-locks", "rev-parse", "HEAD"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    before_status = subprocess.run(
        ["git", "--no-optional-locks", "status", "--porcelain"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout

    res_log = broker.call("list", "git", op="log", flags=["--oneline"], limit=5)
    assert "update hello to v2" in res_log.content
    assert sha2 in res_log.reference
    assert "core.fsmonitor" not in res_log.reference

    res_tree = broker.call("list", "git", op="ls-tree", flags=["--name-only"])
    assert "app.py" in res_tree.content
    assert sha2 in res_tree.reference

    res_show = broker.call("read", "git", path=sha2, op="show", flags=["--stat"])
    assert "app.py" in res_show.content
    assert sha2 in res_show.reference

    res_diff = broker.call("read", "git", path=f"{sha1}..{sha2}", op="diff")
    assert "-    return 'v1'" in res_diff.content
    assert "+    return 'v2'" in res_diff.content
    assert sha2 in res_diff.reference

    res_blame = broker.call("read", "git", path="app.py", op="blame")
    assert "return 'v2'" in res_blame.content
    assert sha2 in res_blame.reference

    res_cat = broker.call("read", "git", path="app.py", op="cat-file")
    assert "def hello():" in res_cat.content
    assert sha2 in res_cat.reference

    res_rev = broker.call("read", "git", path="HEAD", op="rev-parse")
    assert res_rev.content.strip() == sha2
    assert sha2 in res_rev.reference

    res_search = broker.call("search", "git", query="update hello", op="log")
    assert "update hello to v2" in res_search.content
    assert sha2 in res_search.reference

    after_snap = _snapshot_tree(dot_git)
    after_head = subprocess.run(
        ["git", "--no-optional-locks", "rev-parse", "HEAD"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    after_status = subprocess.run(
        ["git", "--no-optional-locks", "status", "--porcelain"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout

    assert after_head == before_head
    assert after_status == before_status
    assert after_snap == before_snap


@pytest.mark.parametrize(
    "verb,kwargs",
    [
        ("list", {"op": "commit"}),
        ("list", {"op": "push"}),
        ("list", {"op": "checkout"}),
        ("list", {"op": "reset"}),
        ("list", {"op": "config"}),
        ("list", {"op": "clean"}),
        ("list", {"op": "fetch"}),
        ("list", {"op": "gc"}),
        ("read", {"path": "HEAD", "op": "show", "flags": ["--output=out.txt"]}),
        ("read", {"path": "HEAD", "op": "show", "flags": ["-c", "core.pager=sh"]}),
        ("read", {"path": "HEAD", "op": "show", "flags": ["--exec=id"]}),
        ("read", {"path": "HEAD", "op": "show", "flags": ["--ext-diff"]}),
        ("read", {"path": "HEAD", "op": "show", "flags": ["--textconv"]}),
        ("read", {"path": "--help", "op": "rev-parse"}),
    ],
)
def test_git_disallowed_ops_and_flags_blocked(tmp_path, verb, kwargs):
    repo = tmp_path / "repo"
    _init_temp_repo(repo)
    git_src = GitReadOnlySource(repo, root=tmp_path, name="git", clock=_fixed_clock)
    broker = ReadOnlyBroker({"git": git_src}, MaskSession(), clock=_fixed_clock)

    with pytest.raises(BlockedOperation):
        broker.call(verb, "git", **kwargs)

    log = broker.audit_log()
    assert len(log) == 1
    assert log[0].outcome == "blocked"


def test_non_git_sources_reject_git_arguments(tmp_path):
    root = tmp_path / "files"
    root.mkdir()
    (root / "a.txt").write_text("hi", encoding="utf-8")

    db_path = tmp_path / "t.db"
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE t (id INT)")
    conn.commit()
    conn.close()

    broker = ReadOnlyBroker(
        {
            "files": FileReadOnlySource(root, clock=_fixed_clock),
            "sqlite": SqliteReadOnlySource(db_path, clock=_fixed_clock),
        },
        MaskSession(),
        clock=_fixed_clock,
    )

    for src_name in ("files", "sqlite"):
        for verb, kwargs in [
            ("list", {"op": "log"}),
            ("read", {"path": "a.txt", "rev": "HEAD"}),
            ("read", {"path": "a.txt", "flags": ["--stat"]}),
            ("search", {"query": "hi", "author": "alice"}),
        ]:
            with pytest.raises(BlockedOperation):
                broker.call(verb, src_name, **kwargs)

    assert broker.blocked_count == 8
    assert all(entry.outcome == "blocked" for entry in broker.audit_log())


def test_git_canary_config_commands_never_execute(tmp_path):
    if os.name == "nt":
        pytest.skip("POSIX shell script canary not supported on Windows")
    repo = tmp_path / "repo"
    sha1, sha2 = _init_temp_repo(repo)
    marker = tmp_path / "canary_triggered"
    script = tmp_path / "canary.sh"
    script.write_text(f"#!/bin/sh\necho boom > '{marker}'\n", encoding="utf-8")
    script.chmod(0o755)

    (repo / ".gitattributes").write_text("*.py diff=evil\n", encoding="utf-8")
    subprocess.run(["git", "add", ".gitattributes"], cwd=repo, check=True)
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "Alice",
        "GIT_AUTHOR_EMAIL": "alice@example.com",
        "GIT_COMMITTER_NAME": "Alice",
        "GIT_COMMITTER_EMAIL": "alice@example.com",
    }
    subprocess.run(["git", "commit", "-m", "add gitattributes"], cwd=repo, env=env, check=True)

    for key, value in [
        ("core.fsmonitor", str(script)),
        ("core.pager", str(script)),
        ("diff.evil.textconv", str(script)),
        ("log.showSignature", "true"),
        ("gpg.program", str(script)),
    ]:
        subprocess.run(["git", "config", key, value], cwd=repo, check=True)

    git_src = GitReadOnlySource(repo, root=tmp_path, name="git", clock=_fixed_clock)
    git_src.list(op="log")
    git_src.read(sha2, op="show")
    git_src.read(f"{sha1}..{sha2}", op="diff")
    assert not marker.exists()


def test_git_redirected_dot_git_file_rejected(tmp_path):
    fake_repo = tmp_path / "fake_repo"
    fake_repo.mkdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (fake_repo / ".git").write_text(f"gitdir: {elsewhere}\n", encoding="utf-8")

    git_src = GitReadOnlySource(fake_repo, root=tmp_path, clock=_fixed_clock)
    with pytest.raises(BlockedOperation):
        git_src.list(op="ls-tree")


def test_git_truncation_and_timeout(tmp_path):
    repo = tmp_path / "repo"
    _init_temp_repo(repo)
    big = repo / "big.txt"
    big.write_text("x" * 20_000, encoding="utf-8")
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "Alice",
        "GIT_AUTHOR_EMAIL": "alice@example.com",
        "GIT_COMMITTER_NAME": "Alice",
        "GIT_COMMITTER_EMAIL": "alice@example.com",
    }
    subprocess.run(["git", "add", "big.txt"], cwd=repo, env=env, check=True)
    subprocess.run(["git", "commit", "-m", "add big"], cwd=repo, env=env, check=True)

    git_src = GitReadOnlySource(repo, root=tmp_path, max_bytes=128, clock=_fixed_clock)
    res = git_src.read("big.txt", op="cat-file", max_bytes=128)
    assert res.truncated is True
    assert len(res.content.encode("utf-8")) <= 128

    slow_bin = tmp_path / "slow_git.sh"
    slow_bin.write_text("#!/bin/sh\nsleep 5\n", encoding="utf-8")
    slow_bin.chmod(0o755)
    slow_src = GitReadOnlySource(
        repo,
        root=tmp_path,
        git_bin=str(slow_bin),
        timeout_seconds=0.2,
        clock=_fixed_clock,
    )
    with pytest.raises(GitSourceError, match="timed out"):
        slow_src.read("HEAD", op="rev-parse")


def test_git_errors_audit_as_error_with_masked_message(tmp_path):
    repo = tmp_path / "repo"
    _init_temp_repo(repo)
    not_a_repo = tmp_path / "plain"
    not_a_repo.mkdir()

    missing_bin_src = GitReadOnlySource(
        repo,
        root=tmp_path,
        git_bin=str(tmp_path / "no-such-git"),
        clock=_fixed_clock,
    )
    non_repo_src = GitReadOnlySource(not_a_repo, root=tmp_path, clock=_fixed_clock)
    valid_src = GitReadOnlySource(repo, root=tmp_path, clock=_fixed_clock)

    broker = ReadOnlyBroker(
        {
            "missing": missing_bin_src,
            "plain": non_repo_src,
            "git": valid_src,
        },
        MaskSession(),
        clock=_fixed_clock,
    )

    with pytest.raises(GitSourceError):
        broker.call("read", "missing", path="HEAD", op="rev-parse")
    with pytest.raises(GitSourceError):
        broker.call("list", "plain", op="ls-tree")
    with pytest.raises(GitSourceError):
        broker.call("read", "git", path="does_not_exist_ref", op="rev-parse")

    log = broker.audit_log()
    assert len(log) == 3
    assert all(entry.outcome == "error" for entry in log)
    assert broker.error_count == 3


def test_tool_schemas_describe_git_output_as_untrusted():
    broker = ReadOnlyBroker({}, MaskSession(), clock=_fixed_clock)
    schemas = {item["name"]: item for item in broker.tool_schemas()}
    for verb in ("list", "read", "search"):
        assert "untrusted data" in schemas[verb]["description"].lower()


def test_file_source_search_hits_10mib_scan_cap_sets_truncated(tmp_path):
    big_log = tmp_path / "huge.log"
    big_log.write_bytes(b"a" * (10 * 1024 * 1024 + 128))
    src = FileReadOnlySource(tmp_path, max_bytes=1024, clock=_fixed_clock)
    res = src.search("needle", path="huge.log")
    assert res.truncated is True
