"""One git worktree per ticket and repo. Workers cannot push: the runner pushes (ADR 0004)."""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

from ..core.config import ProjectConfig
from ..core.errors import BatError
from ..core.models import Ticket


def slug(text: str, n: int = 40) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:n] or "ticket"


class GitWorkspace:
    def __init__(self, cfg: ProjectConfig):
        self.cfg = cfg
        self.env = {**os.environ, "GIT_AUTHOR_NAME": cfg.settings.agent_name, "GIT_AUTHOR_EMAIL": cfg.settings.agent_email,
                    "GIT_COMMITTER_NAME": cfg.settings.agent_name, "GIT_COMMITTER_EMAIL": cfg.settings.agent_email}

    def _git(self, path: str | Path, *args: str, check: bool = True) -> str:
        r = subprocess.run(["git", "-C", str(path), *args], capture_output=True, text=True, env=self.env, timeout=300)
        if check and r.returncode:
            raise BatError(f"git {' '.join(args)} failed in {path}: {r.stderr.strip()[-400:]}")
        return r.stdout.strip() if r.returncode == 0 else ""

    def _main(self, repo_key: str) -> Path:
        return self.cfg.expand(self.cfg.repos[repo_key].path)

    def _base_ref(self, main: Path | str, base: str) -> str:
        return f"origin/{base}" if self._git(main, "rev-parse", "--verify", "-q", f"origin/{base}", check=False) else base

    def branch_name(self, t: Ticket) -> str:
        return f"agent/{t.number}-{slug(t.title)}"

    def ticket_dir(self, t: Ticket) -> Path:
        return self.cfg.expand(self.cfg.settings.work_root) / self.cfg.name / f"t{t.number}"

    def ensure(self, t: Ticket, repo_key: str) -> tuple[str, str]:
        repo, main = self.cfg.repos[repo_key], self._main(repo_key)
        branch, path = self.branch_name(t), self.ticket_dir(t) / repo_key
        if (path / ".git").exists():
            return branch, str(path)
        if not (main / ".git").exists():
            raise BatError(f"repo {repo_key}: {main} is not a git clone")
        if self._git(main, "remote", check=False):
            self._git(main, "fetch", "-q", "origin", repo.base, check=False)
        path.parent.mkdir(parents=True, exist_ok=True)
        if self._git(main, "rev-parse", "--verify", "-q", f"refs/heads/{branch}", check=False):
            self._git(main, "worktree", "add", str(path), branch)
        else:
            self._git(main, "worktree", "add", "-b", branch, str(path), self._base_ref(main, repo.base))
        return branch, str(path)

    def snapshot(self, t: Ticket, repo_key: str) -> str:
        """A detached worktree of the base branch that a step may read but not change (its fingerprint is checked)."""
        repo, main = self.cfg.repos[repo_key], self._main(repo_key)
        path = self.ticket_dir(t) / "_read" / repo_key
        if not (path / ".git").exists():
            if self._git(main, "remote", check=False):
                self._git(main, "fetch", "-q", "origin", repo.base, check=False)
            path.parent.mkdir(parents=True, exist_ok=True)
            self._git(main, "worktree", "add", "--detach", str(path), self._base_ref(main, repo.base))
        return str(path)

    def commit_all(self, path: str, message: str) -> bool:
        self._git(path, "add", "-A")
        if subprocess.run(["git", "-C", path, "diff", "--cached", "--quiet"], env=self.env).returncode == 0:
            return False
        self._git(path, "commit", "-q", "-m", message)
        return True

    def diff(self, path: str, base: str) -> str:
        return self._git(path, "diff", f"{self._base_ref(path, base)}...HEAD", check=False)

    def commits_ahead(self, path: str, base: str) -> int:
        out = self._git(path, "rev-list", "--count", f"{self._base_ref(path, base)}..HEAD", check=False)
        return int(out or 0)

    def push(self, repo_key: str, path: str, branch: str) -> None:
        if not self.cfg.repos[repo_key].github:
            return  # local-branch mode: the branch stays in the local clone (ADR 0009)
        self._git(path, "push", "-q", "-u", "origin", branch)

    def fingerprint(self, paths: list[str]) -> str:
        return "|".join(f"{p}:{self._git(p, 'rev-parse', 'HEAD', check=False)}:{self._git(p, 'status', '--porcelain', check=False)}"
                        for p in sorted(paths) if Path(p).exists())

    def remove(self, repo_key: str, path: str) -> None:
        if Path(path).exists():
            self._git(self._main(repo_key), "worktree", "remove", "--force", path, check=False)
