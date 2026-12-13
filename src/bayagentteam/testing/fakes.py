"""In-memory fakes for pack and plugin authors: a board, a code host and a scriptable Claude runtime.
They obey the same rules as the real adapters: writes are idempotent by key, decisions come from comments."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Callable

from ..adapters.github import MARK, parse_commands
from ..core.models import AuthStatus, Decision, RunRequest, RunResult, Ticket


def _later(seconds: int = 5) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat(timespec="seconds")


class FakeTasks:
    def __init__(self, project: str, board: str = "fake/board"):
        self.project, self.board = project, board
        self.issues: dict[int, dict] = {}

    def add(self, title: str, body: str = "", labels: list[str] | None = None, author: str = "owner") -> Ticket:
        n = len(self.issues) + 1
        t = Ticket(project=self.project, board=self.board, number=n, title=title, body=body, labels=labels or [], author=author,
                   url=f"https://github.com/{self.board}/issues/{n}")
        self.issues[n] = {"t": t, "status": "ready", "comments": []}
        return t

    def say(self, n: int, text: str, user: str = "owner"):
        """Simulate a person commenting on issue n (always later than the gate was opened)."""
        self.issues[n]["comments"].append({"user": {"login": user}, "body": text, "created_at": _later()})

    def status(self, n: int) -> str:
        return self.issues[n]["status"]

    def bodies(self, n: int) -> list[str]:
        return [c["body"] for c in self.issues[n]["comments"]]

    # ---- TaskBackend ----
    def ensure_setup(self, board): pass

    def list_by_status(self, board, status):
        return [i["t"] for i in self.issues.values() if i["status"] == status]

    def set_status(self, t, status):
        self.issues[t.number]["status"] = status

    def comment(self, t, body, key):
        cs = self.issues[t.number]["comments"]
        if not any(c.get("key") == key for c in cs):
            cs.append({"user": {"login": "bot"}, "body": f"{body}\n{MARK}key={key} -->", "created_at": _later(0), "key": key})

    def find_decisions(self, t, since, allowed):
        return parse_commands(self.issues[t.number]["comments"], allowed, since, None)

    def create(self, project, board, title, body, labels):
        return self.add(title, body, labels)


class FakeCode:
    def __init__(self):
        self.prs: dict[str, str] = {}
        self.scripted: list[Decision] = []
        self.linked: list[dict] = []

    def open_pr(self, repo_key, branch, title, body, key):
        return self.prs.setdefault(key, f"https://github.com/fake/{repo_key}/pull/{len(self.prs) + 1}")

    def find_decisions(self, pr_urls, since, allowed):
        return list(self.scripted)

    def link_prs(self, pr_urls, order):
        self.linked.append(dict(pr_urls))


class FakeNotifier:
    def notify(self, t, message, key, level="info"): pass


class FakeRuntime:
    """handler(req) -> RunResult. The default plans one step, makes workers write change.txt and chats back."""

    def __init__(self, handler: Callable[[RunRequest], RunResult] | None = None):
        self.calls: list[RunRequest] = []
        self.handler = handler

    def check(self) -> AuthStatus:
        return AuthStatus(ok=True, credential="fake")

    def run(self, req: RunRequest) -> RunResult:
        self.calls.append(req)
        if self.handler and (r := self.handler(req)) is not None:
            return r
        props = (req.schema_ or {}).get("properties", {})
        if "steps" in props:
            h = req.meta["plan_hint"]
            return RunResult(ok=True, data={"summary": "do it", "steps": [{"id": "s1", "repo": h["repo"], "role": h["role"], "goal": "make the change",
                                                                           "acceptance": ["change.txt exists"]}]}, turns=1, cost_estimate=0.01)
        if "ops" in props:
            return RunResult(ok=True, data={"ops": []}, turns=1)
        if req.tools:
            from pathlib import Path
            (Path(req.cwd) / "change.txt").write_text("done\n")
            return RunResult(ok=True, text="made the change", turns=2, cost_estimate=0.05)
        return RunResult(ok=True, text="looks fine", turns=1, cost_estimate=0.01)
