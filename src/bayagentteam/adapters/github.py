"""GitHub Issues as the task board and the `gh` CLI as the code host (ADR 0004, 0005).

Adapters hold no workflow logic. Every write carries a key: comments embed it as a hidden marker,
PRs are found by head branch before one is created.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time

from ..core.config import ProjectConfig
from ..core.errors import BatError
from ..core.models import Decision, Status, Ticket

LABELS = {s: f"agent:{s}" for s in ("ready", "working", "waiting", "review", "done", "blocked")}
MARK = "<!-- bat:"
_CMD = re.compile(r"^/(approve|changes|reject)\b[ \t]*(.*)$", re.M | re.I)
_TRANSIENT = re.compile(r"timeout|timed out|502|503|504|connection|rate limit|temporarily", re.I)


def parse_commands(comments: list[dict], allowed: list[str], since: str, repo: str | None) -> list[Decision]:
    """Pure: turn issue/PR comments into decisions. Bot comments, strangers and old comments are ignored."""
    ok = {a.lower() for a in allowed}
    out = []
    for c in sorted(comments, key=lambda c: c.get("created_at", "")):
        user = (c.get("user") or {}).get("login", "").lower()
        body = c.get("body") or ""
        if user not in ok or MARK in body or c.get("created_at", "") <= since:
            continue
        m = _CMD.search(body)
        if not m:
            continue
        feedback = (m.group(2) + body[m.end():]).strip() if m.group(1).lower() == "changes" else ""
        out.append(Decision(kind=m.group(1).lower(), repo=repo, feedback=feedback, by=user, at=c["created_at"]))
    return out


class Gh:
    """Thin wrapper over the gh CLI with retry on transient errors."""

    def __init__(self, token_env: str | None):
        self.env = dict(os.environ)
        if token_env and os.environ.get(token_env):
            self.env["GH_TOKEN"] = os.environ[token_env]  # one token per project (HLD 4)

    def __call__(self, *args: str, input: str | None = None) -> str:
        for attempt in range(3):
            r = subprocess.run(["gh", *args], capture_output=True, text=True, env=self.env, input=input, timeout=120)
            if r.returncode == 0:
                return r.stdout
            if attempt < 2 and _TRANSIENT.search(r.stderr):
                time.sleep(2 ** attempt)
                continue
            raise BatError(f"gh {' '.join(args[:3])} failed: {r.stderr.strip()[-400:]}")
        raise AssertionError

    def json(self, *args: str):
        return json.loads(self(*args) or "null")

    def comments(self, repo: str, number: int) -> list[dict]:
        out = self(  # --paginate prints one JSON array per page
            "api", f"repos/{repo}/issues/{number}/comments", "--paginate", "--jq", ".[]|{user:{login:.user.login},body:.body,created_at:.created_at}")
        return [json.loads(line) for line in out.splitlines() if line.strip()]


class GithubTasks:
    def __init__(self, cfg: ProjectConfig):
        self.cfg, self.gh = cfg, Gh(cfg.github_token_env)

    def ensure_setup(self, board: str) -> None:
        for name in LABELS.values():
            self.gh("label", "create", name, "-R", board, "--force", "--color", "5319e7", "--description", "BayAgentTeam state")

    def _ticket(self, board: str, i: dict) -> Ticket:
        return Ticket(project=self.cfg.name, board=board, number=i["number"], title=i["title"], body=i.get("body") or "",
                      labels=[l["name"] for l in i["labels"]], author=(i.get("author") or {}).get("login", ""), url=i["url"])

    def list_by_status(self, board: str, status: Status) -> list[Ticket]:
        items = self.gh.json("issue", "list", "-R", board, "--label", LABELS[status], "--state", "open",
                             "--json", "number,title,body,labels,author,url", "--limit", "50")
        return [self._ticket(board, i) for i in items]

    def set_status(self, t: Ticket, status: Status) -> None:
        args = ["issue", "edit", str(t.number), "-R", t.board, "--add-label", LABELS[status]]
        have = {l for l in self._labels(t)}
        for s, name in LABELS.items():
            if s != status and name in have:
                args += ["--remove-label", name]
        self.gh(*args)
        if status == "done":
            self.gh("issue", "close", str(t.number), "-R", t.board, "--reason", "completed")
        t.labels = [l for l in t.labels if not l.startswith("agent:")] + [LABELS[status]]

    def _labels(self, t: Ticket) -> list[str]:
        return [l["name"] for l in self.gh.json("issue", "view", str(t.number), "-R", t.board, "--json", "labels")["labels"]]

    def comment(self, t: Ticket, body: str, key: str) -> None:
        marker = f"{MARK}key={key} -->"
        if any(marker in (c.get("body") or "") for c in self.gh.comments(t.board, t.number)):
            return
        self.gh("issue", "comment", str(t.number), "-R", t.board, "--body-file", "-", input=f"{body}\n\n{marker}")

    def find_decisions(self, t: Ticket, since: str, allowed: list[str]) -> list[Decision]:
        return parse_commands(self.gh.comments(t.board, t.number), allowed, since, None)

    def create(self, project: str, board: str, title: str, body: str, labels: list[str]) -> Ticket:
        args = ["issue", "create", "-R", board, "--title", title, "--body", body]
        for l in labels:
            try:
                self.gh("label", "create", l, "-R", board)  # a label that already exists keeps its colour
            except BatError as e:
                if "already exists" not in str(e):
                    raise
            args += ["--label", l]
        url = self.gh(*args).strip()
        number = int(url.rsplit("/", 1)[1])
        return self._ticket(board, self.gh.json("issue", "view", str(number), "-R", board, "--json", "number,title,body,labels,author,url"))


class GithubCode:
    def __init__(self, cfg: ProjectConfig):
        self.cfg, self.gh = cfg, Gh(cfg.github_token_env)

    def open_pr(self, repo_key: str, branch: str, title: str, body: str, key: str) -> str:
        repo = self.cfg.repos[repo_key]
        if not repo.github:
            return f"local:{repo_key}:{branch}"  # local-branch mode, no remote to open a PR on
        found = self.gh.json("pr", "list", "-R", repo.github, "--head", branch, "--state", "all", "--json", "url,state")
        if found:
            return found[0]["url"]
        return self.gh("pr", "create", "-R", repo.github, "--head", branch, "--base", repo.base,
                       "--title", title, "--body", body).strip().splitlines()[-1]

    @staticmethod
    def _split(url: str) -> tuple[str, int]:
        m = re.match(r"https://github\.com/([^/]+/[^/]+)/pull/(\d+)", url)
        if not m:
            raise BatError(f"not a PR url: {url}")
        return m.group(1), int(m.group(2))

    def find_decisions(self, pr_urls: dict[str, str], since: str, allowed: list[str]) -> list[Decision]:
        out: list[Decision] = []
        for key, url in pr_urls.items():
            if url.startswith("local:"):
                continue
            repo, n = self._split(url)
            out += parse_commands(self.gh.comments(repo, n), allowed, since, key)
            st = self.gh.json("pr", "view", url, "--json", "state,mergedAt")
            if st["state"] == "MERGED":  # a merge counts as approval (ADR 0005)
                out.append(Decision(kind="approve", repo=key, by="github:merged", at=st["mergedAt"]))
            elif st["state"] == "CLOSED":
                out.append(Decision(kind="reject", repo=key, by="github:closed", at="9999"))
        return out

    def link_prs(self, pr_urls: dict[str, str], order: list[str]) -> None:
        real = {k: u for k, u in pr_urls.items() if not u.startswith("local:")}
        if len(real) < 2:
            return
        ordered = [k for k in order if k in real] + [k for k in real if k not in order]
        section = "\n\n<!-- bat:siblings -->\n**Sibling PRs, merge in this order:**\n" + "\n".join(
            f"{i}. {real[k]} ({k})" for i, k in enumerate(ordered, 1)) + "\n<!-- /bat:siblings -->"
        for k, url in real.items():
            body = self.gh.json("pr", "view", url, "--json", "body")["body"] or ""
            body = re.sub(r"\n*<!-- bat:siblings -->.*<!-- /bat:siblings -->", "", body, flags=re.S)
            self.gh("pr", "edit", url, "--body-file", "-", input=body + section)


class TicketCommentNotifier:
    def __init__(self, cfg: ProjectConfig, task):
        self.task = task

    def notify(self, t: Ticket, message: str, key: str, level: str = "info") -> None:
        self.task.comment(t, message, key)
