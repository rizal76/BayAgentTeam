"""Plain data the core passes around. No third-party imports beyond pydantic."""
from __future__ import annotations

from typing import Any, Literal, TypedDict

from pydantic import BaseModel, Field

Status = Literal["ready", "working", "waiting", "review", "done", "blocked"]
Scope = Literal["owner", "role", "project"]
StepStatus = Literal["todo", "doing", "done", "rework", "failed"]


class Ticket(BaseModel):
    project: str
    board: str  # the board repo, or the repo that holds the issue
    number: int
    title: str
    body: str = ""
    labels: list[str] = []
    author: str
    url: str = ""

    @property
    def key(self) -> str:
        return f"{self.project}/{self.board}#{self.number}"


class Decision(BaseModel):
    kind: Literal["approve", "changes", "reject"]
    repo: str | None = None  # None = the whole ticket
    feedback: str = ""
    by: str
    at: str  # ISO 8601, UTC


class Passage(BaseModel):
    source: str
    text: str
    ref: str = ""


class Note(BaseModel):
    id: str
    scope: Scope
    text: str


class Role(BaseModel):
    name: str
    kind: Literal["chat", "worker"]
    layer: str = "builtin"  # pack, library or builtin
    repo_kinds: list[str] = []
    model: str = "sonnet"
    runtime: str | None = None  # a key of project `runtimes:`; None = the default runtime
    max_turns: int = 20
    tools: list[str] = []
    deny: list[str] = []
    memory_read: list[Scope] = ["owner", "role", "project"]
    memory_write: list[Scope] = ["role", "project"]
    knowledge: list[str] = []
    always_load: list[str] = []
    skills: list[str] = []  # skill names loaded into this role's prompt only
    output: str = "markdown"  # markdown | json:<schema> | pr
    prompt: str = ""


class Step(BaseModel):
    id: str
    repo: str
    role: str
    goal: str
    acceptance: list[str] = []
    depends_on: list[str] = []
    reads: list[str] = Field(default=[], description="other repos this step must read but not change, e.g. code an investigation or plan in docs is about")


class Plan(BaseModel):
    summary: str
    steps: list[Step] = Field(min_length=1)


class StepState(TypedDict, total=False):
    id: str
    repo: str
    role: str
    goal: str
    acceptance: list[str]
    depends_on: list[str]
    reads: list[str]
    read_copies: dict[str, str]
    status: StepStatus
    branch: str
    worktree: str
    attempts: int
    qa_passed: bool
    qa_report: str
    summary: str
    pr_url: str
    setup_done: bool
    feedback: str


class TicketState(TypedDict, total=False):
    project: str
    workflow: str
    board: str
    issue_number: int
    title: str
    body: str
    labels: list[str]
    author: str
    url: str
    plan_summary: str
    steps: list[dict]  # StepState
    current: str  # id of the step being worked
    review_notes: str
    pr_urls: dict[str, str]  # repo key to PR url (or local:<repo>:<branch>)
    gate_opened_at: str
    decisions: dict[str, dict]  # repo key or "*" to Decision
    output_ref: str
    usage_estimate: float
    thread: str
    failure: str
    plan_feedback: str
    gate_kind: str  # plan | owner: which gate the run is paused at
    plan_attempts: int
    cycle: int  # how many times the owner gate has sent work back
    final: str  # done | blocked, set by the terminal nodes


# ---- Claude runtime ----------------------------------------------------------

class RunRequest(BaseModel):
    role: str
    prompt: str
    system: str = ""
    cwd: str
    add_dirs: list[str] = []
    tools: list[str] = []
    deny: list[str] = []
    schema_: dict[str, Any] | None = Field(default=None, alias="schema")
    model: str = "sonnet"
    max_turns: int = 20
    timeout_s: int = 1800
    meta: dict[str, Any] = {}  # hints for dry-run and tracing, never sent to a model

    model_config = {"populate_by_name": True}


class RunResult(BaseModel):
    ok: bool
    text: str = ""
    data: dict | None = None
    session_id: str = ""
    turns: int = 0
    usage: dict = {}
    cost_estimate: float | None = None
    error: str | None = None  # error code, see adapters/claude_cli.py
    error_detail: str = ""


class AuthStatus(BaseModel):
    ok: bool
    credential: str  # subscription | oauth_token | api_key | none
    detail: str = ""
