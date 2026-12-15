"""Ports: the only way the core touches the outside world. Adapters implement them."""
from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from typing import Protocol

from .models import AuthStatus, Decision, Passage, RunRequest, RunResult, Status, Ticket


class TaskBackend(Protocol):
    def ensure_setup(self, board: str) -> None: ...
    def list_by_status(self, board: str, status: Status) -> list[Ticket]: ...
    def set_status(self, t: Ticket, status: Status) -> None: ...
    def comment(self, t: Ticket, body: str, key: str) -> None: ...  # idempotent by key
    def find_decisions(self, t: Ticket, since: str, allowed: list[str]) -> list[Decision]: ...
    def create(self, project: str, board: str, title: str, body: str, labels: list[str]) -> Ticket: ...


class CodeHost(Protocol):
    def open_pr(self, repo_key: str, branch: str, title: str, body: str, key: str) -> str: ...
    def find_decisions(self, pr_urls: dict[str, str], since: str, allowed: list[str]) -> list[Decision]: ...
    def link_prs(self, pr_urls: dict[str, str], order: list[str]) -> None: ...


class Workspace(Protocol):
    def ensure(self, t: Ticket, repo_key: str) -> tuple[str, str]: ...  # (branch, path)
    def commit_all(self, path: str, message: str) -> bool: ...
    def diff(self, path: str, base: str) -> str: ...
    def commits_ahead(self, path: str, base: str) -> int: ...
    def push(self, repo_key: str, path: str, branch: str) -> None: ...
    def fingerprint(self, paths: list[str]) -> str: ...  # HEAD + status of each path, to detect edits
    def remove(self, repo_key: str, path: str) -> None: ...
    def snapshot(self, t: Ticket, repo_key: str) -> str: ...  # read-only copy of origin/<base> for reference


class ClaudeRuntime(Protocol):
    def run(self, req: RunRequest) -> RunResult: ...
    def check(self) -> AuthStatus: ...


class KnowledgeSource(Protocol):
    name: str

    def search(self, query: str, k: int = 4) -> list[Passage]: ...


class Notifier(Protocol):
    def notify(self, t: Ticket, message: str, key: str, level: str = "info") -> None: ...


class Tracer(Protocol):
    def span(self, name: str, **attrs) -> AbstractContextManager: ...
    def flush(self) -> None: ...


@dataclass
class Ports:
    task: TaskBackend
    code: CodeHost
    workspace: Workspace
    runtime: ClaudeRuntime
    notifier: Notifier
    tracer: Tracer
    runtimes: dict[str, ClaudeRuntime] = field(default_factory=dict)  # named, picked by Role.runtime

    def runtime_for(self, name: str | None) -> ClaudeRuntime:
        return self.runtimes.get(name, self.runtime) if name else self.runtime
