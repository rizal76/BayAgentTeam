"""The runner: one polling pass over every project (LLD 4). Leases make a pass safe to repeat or overlap."""
from __future__ import annotations

import logging
import time
from datetime import datetime, timezone

from langgraph.types import Command

from ..core.config import ProjectConfig
from ..core.errors import RateLimited
from ..core.models import Ticket
from ..nodes.base import ticket_of
from .context import Context
from .decisions import settle
from .store import now_iso

log = logging.getLogger("bayagentteam")


def pick_workflow(cfg: ProjectConfig, t: Ticket) -> str:
    for rule in cfg.workflows:
        if rule.when is None or set(rule.when.get("labels_any", [])) & set(t.labels):
            return rule.file
    return cfg.workflows[-1].file


def initial_state(t: Ticket, workflow: str, thread: str) -> dict:
    return {"project": t.project, "workflow": workflow, "board": t.board, "issue_number": t.number, "title": t.title, "body": t.body,
            "labels": t.labels, "author": t.author, "url": t.url, "thread": thread, "usage_estimate": 0.0}


def _cfg(thread: str) -> dict:
    return {"configurable": {"thread_id": thread}, "recursion_limit": 100}


def block(ctx: Context, t: Ticket, e: Exception, thread: str):
    """A failed node blocks the ticket and says why (HLD 3). Nothing fails silently."""
    ctx.ports.task.comment(t, f"Blocked by an error:\n```\n{type(e).__name__}: {str(e)[-1200:]}\n```\nFix the cause, then relabel the ticket `agent:ready` to start a new run.",
                           f"error:{thread}")
    ctx.ports.task.set_status(t, "blocked")


def run_graph(ctx: Context, graph, payload, run_id: int, thread: str, t: Ticket) -> str:
    """Run or resume a graph. Returns the run status: review, waiting, done or blocked."""
    ctx.current_run = run_id
    store, cfg = ctx.store, _cfg(thread)
    try:
        graph.invoke(payload, cfg)
        snap = graph.get_state(cfg)
        status = "review" if snap.next else (snap.values.get("final") or "done")
    except RateLimited as e:
        ctx.ports.task.set_status(t, "waiting")
        store.run_set(run_id, "waiting", e.retry_at)
        log.warning("%s rate limited until %s", t.key, e.retry_at)
        return "waiting"
    except Exception as e:  # noqa: BLE001 - every node failure must end up on the ticket
        log.exception("%s failed", t.key)
        try:
            block(ctx, t, e, thread)
        finally:
            store.run_set(run_id, "blocked")
        return "blocked"
    finally:
        ctx.ports.tracer.flush()
    store.run_set(run_id, status)
    return status


def start_ready(ctx: Context) -> int:
    cfg, owners = ctx.project, [o.lower() for o in ctx.project.owner.github_logins]
    board = cfg.board_for()
    for t in ctx.ports.task.list_by_status(board, "ready"):
        if t.author.lower() not in owners:
            log.warning("ignoring %s: author %s is not an owner", t.key, t.author)  # prompt-injection guard (HLD 4)
            continue
        with ctx.store.lease(cfg.name, t.key) as got:
            if not got:
                return 0  # busy: one active ticket per project
            wf = pick_workflow(cfg, t)
            run_id, thread = ctx.store.run_create(cfg.name, t.board, t.number, wf)
            ctx.ports.task.set_status(t, "working")
            run_graph(ctx, ctx.graph(wf), initial_state(t, wf, thread), run_id, thread, t)
        return 1  # at most one ticket per project per pass
    return 0


def resume_reviewed(ctx: Context) -> int:
    cfg, n = ctx.project, 0
    owners = cfg.owner.github_logins
    for t in ctx.ports.task.list_by_status(cfg.board_for(), "review"):
        run = ctx.store.run_latest(cfg.name, t.board, t.number)
        if not run or run["status"] != "review":
            continue
        graph = ctx.graph(run["workflow"])
        snap = graph.get_state(_cfg(run["thread_id"]))
        if not snap.next:
            continue
        v = snap.values
        ds = ctx.ports.task.find_decisions(t, v["gate_opened_at"], owners)
        ds += ctx.ports.code.find_decisions(v.get("pr_urls", {}), v["gate_opened_at"], owners) if v.get("pr_urls") else []
        decision = settle(ds, list(v.get("pr_urls", {})))
        if decision is None:
            continue
        with ctx.store.lease(cfg.name, t.key) as got:
            if not got:
                continue
            ctx.current_run = run["id"]
            fb = "\n".join(d["feedback"] for d in decision.values() if d["feedback"])
            if fb and "changes" in cfg.memory.extract_on:
                lines = ctx.memory.learn(ctx, t, fb, "tech_lead" if v.get("gate_kind") == "plan" else (v["steps"][0]["role"] if v.get("steps") else "tech_lead"), f"{t.key} owner feedback")
                if lines:
                    ctx.ports.task.comment(t, "Memory:\n" + "\n".join(f"- {l}" for l in lines), f"memory:{run['thread_id']}:{v.get('cycle', 0)}")
            ctx.ports.task.set_status(t, "working")
            run_graph(ctx, graph, Command(resume=decision), run["id"], run["thread_id"], t)
            n += 1
    return n


def resume_waiting(ctx: Context) -> int:
    n = 0
    for run in ctx.store.runs_waiting_due(ctx.project.name):
        graph = ctx.graph(run["workflow"])
        v = graph.get_state(_cfg(run["thread_id"])).values
        t = ticket_of(v)
        with ctx.store.lease(ctx.project.name, t.key) as got:
            if not got:
                continue
            ctx.ports.task.set_status(t, "working")
            run_graph(ctx, graph, None, run["id"], run["thread_id"], t)  # None resumes from the last checkpoint
            n += 1
    return n


def poll_once(ctxs: list[Context]) -> dict[str, int]:
    out = {"resumed": 0, "waiting": 0, "started": 0}
    for ctx in ctxs:
        if not ctx.ready:
            ctx.ports.task.ensure_setup(ctx.project.board_for())
            ctx.ready = True
        out["resumed"] += resume_reviewed(ctx)
        out["waiting"] += resume_waiting(ctx)
        out["started"] += start_ready(ctx)
    return out


def loop(ctxs: list[Context], seconds: int):
    while True:
        try:
            log.info("pass: %s", poll_once(ctxs))
        except Exception:  # noqa: BLE001 - a bad pass must not kill an unattended runner
            log.exception("poll pass failed")
        time.sleep(seconds)
