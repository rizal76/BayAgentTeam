import os
import subprocess
from pathlib import Path

import pytest
import yaml

from bayagentteam.adapters.git_workspace import GitWorkspace
from bayagentteam.adapters.tracing import NullTracer
from bayagentteam.core.config import load_pack
from bayagentteam.core.ports import Ports
from bayagentteam.engine.context import build_context
from bayagentteam.engine.store import Store
from bayagentteam.testing.fakes import FakeCode, FakeNotifier, FakeRuntime, FakeTasks


def git(*a, cwd):
    subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True,
                   env={"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t", "PATH": "/usr/bin:/bin:/opt/homebrew/bin", "HOME": str(cwd)})


class World:
    """A pack, a real git clone with a local bare origin, and fakes for the board, code host and model."""

    def __init__(self, tmp: Path, extra: dict | None = None, repos: dict[str, str] | None = None, local: bool = False):
        repos = repos or {"app": "service"}  # key -> kind
        clones = {}
        for key in repos:
            origin, clone = tmp / f"{key}-origin.git", tmp / key
            origin.mkdir()
            git("init", "-q", "--bare", "-b", "main", cwd=origin)
            clone.mkdir()
            git("init", "-q", "-b", "main", cwd=clone)
            (clone / "README.md").write_text(f"{key}\n")
            git("add", "-A", cwd=clone)
            git("commit", "-q", "-m", "init", cwd=clone)
            git("remote", "add", "origin", str(origin), cwd=clone)
            git("push", "-q", "-u", "origin", "main", cwd=clone)
            clones[key] = clone
        clone = clones["app"] if "app" in clones else next(iter(clones.values()))
        pack = tmp / "pack"
        pack.mkdir()
        cfg = {"name": "demo", "owner": {"github_logins": ["owner"]}, "board": {"mode": "central", "repo": "fake/board"},
               "settings": {"work_root": str(tmp / "work"), "db_path": str(tmp / "state.db")},
               "repos": {k: {"github": None if local else f"fake/{k}", "kind": kind, "path": str(clones[k]), "base": "main", "test_cmd": "test -f change.txt"}
                         for k, kind in repos.items()},
               "repo_order": list(repos), "limits": {"max_attempts": 2}, **(extra or {})}
        (pack / "project.yaml").write_text(yaml.safe_dump(cfg))
        self.cfg = load_pack(pack)
        self.tasks, self.code, self.runtime = FakeTasks("demo"), FakeCode(), FakeRuntime()
        self.ports = Ports(task=self.tasks, code=self.code, workspace=GitWorkspace(self.cfg), runtime=self.runtime,
                           notifier=FakeNotifier(), tracer=NullTracer())
        self.ctx = build_context(self.cfg, ports=self.ports, store=Store(fresh_db_target(self.cfg.settings.db_path)))
        self.clone = clone

    def once(self):
        from bayagentteam.engine.runner import poll_once
        return poll_once([self.ctx])


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def fresh_db_target(sqlite_path: str) -> str:
    """SQLite by default. With BAT_TEST_DATABASE_URL set, a fresh Postgres schema per test (same suite, other backend)."""
    url = os.environ.get("BAT_TEST_DATABASE_URL")
    if not url:
        return sqlite_path
    import uuid

    import psycopg

    schema = "t_" + uuid.uuid4().hex[:12]
    with psycopg.connect(url, autocommit=True) as c:
        c.execute(f"create schema {schema}")
    return f"{url}{'&' if '?' in url else '?'}options=-csearch_path%3D{schema}"
