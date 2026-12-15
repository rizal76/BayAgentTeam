"""Context: everything a node may use. Built once per project by the runner."""
from __future__ import annotations

import os
import tempfile
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field

from ..core.config import ProjectConfig, find_workflow, load_workflow
from ..core.errors import RuntimeFailure, UsageCapExceeded
from ..core.models import Role, RunRequest, RunResult, Ticket
from ..core.ports import Ports
from ..core.prompts import assemble
from ..core.roles import load_role, load_skills
from ..knowledge.service import KnowledgeService
from ..memory.service import MemoryService
from .store import Store

BLOCKING = {"auth_missing", "auth_expired", "tool_denied"}
CHAT_TOOLS = {"WebSearch", "WebFetch"}  # read-only tools a chat role may list (ADR 0019); it never edits files


@dataclass
class Context:
    project: ProjectConfig
    ports: Ports
    store: Store
    memory: MemoryService
    knowledge: KnowledgeService
    checkpointer: object = None
    current_run: int = 0
    ready: bool = False  # board labels created
    _roles: dict = field(default_factory=dict)
    _graphs: dict = field(default_factory=dict)
    _slot: threading.Semaphore = None  # type: ignore

    def __post_init__(self):
        self._slot = threading.Semaphore(self.project.runtime.max_parallel)

    def role(self, name: str) -> Role:
        if name not in self._roles:
            self._roles[name] = load_role(self.project, name)
        return self._roles[name]

    def scratch(self) -> str:
        d = self.project.expand(self.project.settings.work_root) / self.project.name / "scratch"
        d.mkdir(parents=True, exist_ok=True)  # chat roles run here: an empty folder, no tools
        return str(d)

    def graph(self, name: str):
        if name not in self._graphs:
            from .compiler import compile_workflow

            self._graphs[name] = compile_workflow(load_workflow(find_workflow(self.project, name)), self, self.checkpointer)
        return self._graphs[name]

    def system_for(self, role: Role, query: str) -> str:
        notes = self.memory.load(role.name, list(role.memory_read))
        passages = self.knowledge.search(role.knowledge, query) if role.knowledge else []
        return assemble(role, self.project.root, notes, passages, load_skills(self.project, role))

    def env_for_repos(self, steps: list[dict] = ()) -> dict[str, str]:
        """BAT_REPO_PATH_<REPO> for setup/test commands: the ticket's own worktree once it has one, else the main clone,
        so a ticket that changes shared and backend tests backend against its shared change."""
        env = {f"BAT_REPO_PATH_{k.upper()}": str(self.project.expand(r.path)) for k, r in self.project.repos.items()}
        return env | {f"BAT_REPO_PATH_{s['repo'].upper()}": s["worktree"] for s in steps if s.get("worktree")}

    @contextmanager
    def runtime_slot(self):
        with self._slot:
            yield

    def run_role(self, node: str, role: Role, prompt: str, cwd: str | None = None, schema: dict | None = None,
                 add_dirs: list[str] | None = None, query: str = "", meta: dict | None = None) -> RunResult:
        """The one place a role talks to Claude: cap check, slot, trace span, usage accounting."""
        cap = self.project.limits.max_usage_per_ticket
        if cap is not None and self.current_run:
            used = self.store.q("select usage_estimate u from runs where id=?", (self.current_run,))[0]["u"]
            if used >= cap:
                raise UsageCapExceeded(f"estimated usage {used:.2f} reached the cap {cap:.2f}")
        worker = role.kind == "worker"
        req = RunRequest(
            role=role.name, prompt=prompt, system=self.system_for(role, query or prompt), cwd=cwd or self.scratch(),
            add_dirs=[*(add_dirs or []), *(str(d) for _, _, d in load_skills(self.project, role))], tools=role.tools if worker else [t for t in role.tools if t in CHAT_TOOLS], deny=role.deny if worker else [], schema=schema,
            model=role.model, max_turns=role.max_turns, meta=meta or {})
        with self.runtime_slot(), self.ports.tracer.span(node, role=role.name, model=role.model, project=self.project.name, run=self.current_run) as sp:
            res = self.ports.runtime_for(role.runtime).run(req)
            sp.update(ok=res.ok, turns=res.turns, cost=res.cost_estimate, usage=res.usage, error=res.error)
        if self.current_run:
            self.store.usage_add(self.current_run, node, role.name, role.model, res.turns, res.cost_estimate or 0.0)
        if res.error in BLOCKING:
            raise RuntimeFailure(res.error, res.error_detail)
        return res


def open_store(cfg: ProjectConfig) -> Store:
    return Store(os.environ.get("BAT_DATABASE_URL") or cfg.settings.database_url or cfg.settings.db_path)


def make_checkpointer(store: Store):
    """LangGraph checkpoints live in the same database as the run table."""
    if store.kind == "postgres":
        import psycopg
        from langgraph.checkpoint.postgres import PostgresSaver
        from psycopg.rows import dict_row

        saver = PostgresSaver(psycopg.connect(store.target, autocommit=True, row_factory=dict_row))
        with store.advisory():
            saver.setup()
        return saver
    import sqlite3

    from langgraph.checkpoint.sqlite import SqliteSaver

    saver = SqliteSaver(sqlite3.connect(store.target, check_same_thread=False))
    saver.setup()
    return saver


def build_context(cfg: ProjectConfig, ports: Ports | None = None, store: Store | None = None, runtime: str | None = None) -> Context:
    from ..plugins import build_ports

    store = store or open_store(cfg)
    return Context(project=cfg, ports=ports or build_ports(cfg, runtime), store=store,
                   memory=MemoryService(store, cfg.name, cfg.root), knowledge=KnowledgeService(cfg),
                   checkpointer=make_checkpointer(store))
