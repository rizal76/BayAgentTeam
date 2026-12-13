"""SQLite state: runs, leases, usage log, memory notes. One file per machine (ADR 0003)."""
from __future__ import annotations

import os
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

SCHEMA = """
create table if not exists runs (
  id integer primary key autoincrement, project text not null, board text not null,
  issue_number integer not null, workflow text not null, thread_id text not null unique,
  status text not null, wait_until text, started_at text not null, finished_at text,
  usage_estimate real not null default 0);
create index if not exists runs_ticket on runs (project, board, issue_number, id desc);
create table if not exists leases (
  lease_key text primary key, ticket_key text not null, holder text not null, expires_at real not null);
create table if not exists usage_log (
  id integer primary key autoincrement, run_id integer not null, node text not null, role text,
  model text, turns integer, estimate real, at text not null);
create table if not exists notes (
  id text primary key, project text not null, scope text not null, role text, text text not null,
  source text not null default '', created_at text not null);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: str):
        path = os.path.expanduser(path)
        if path != ":memory:":
            os.makedirs(os.path.dirname(path), exist_ok=True)
        self.path = path
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)  # autocommit
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        self.db.executescript(SCHEMA)
        self.holder = f"{os.getpid()}-{uuid.uuid4().hex[:6]}"

    def q(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        with self.lock:
            return self.db.execute(sql, args).fetchall()

    # ---- runs -------------------------------------------------------------
    def run_create(self, project: str, board: str, number: int, workflow: str) -> tuple[int, str]:
        thread = f"{project}:{board}#{number}@{int(time.time() * 1000)}"
        with self.lock:
            cur = self.db.execute(
                "insert into runs (project, board, issue_number, workflow, thread_id, status, started_at) values (?,?,?,?,?,?,?)",
                (project, board, number, workflow, thread, "running", now_iso()))
        return cur.lastrowid, thread

    def run_latest(self, project: str, board: str, number: int):
        r = self.q("select * from runs where project=? and board=? and issue_number=? order by id desc limit 1",
                   (project, board, number))
        return r[0] if r else None

    def run_set(self, run_id: int, status: str, wait_until: datetime | None = None):
        done = now_iso() if status in ("done", "blocked") else None
        self.q("update runs set status=?, wait_until=?, finished_at=coalesce(?, finished_at) where id=?",
               (status, wait_until.isoformat() if wait_until else None, done, run_id))

    def runs_waiting_due(self, project: str):
        return self.q("select * from runs where project=? and status='waiting' and wait_until<=?", (project, now_iso()))

    def run_list(self, project: str | None = None, limit: int = 30):
        if project:
            return self.q("select * from runs where project=? order by id desc limit ?", (project, limit))
        return self.q("select * from runs order by id desc limit ?", (limit,))

    def usage_add(self, run_id: int, node: str, role: str | None, model: str | None, turns: int, estimate: float):
        self.q("insert into usage_log (run_id,node,role,model,turns,estimate,at) values (?,?,?,?,?,?,?)",
               (run_id, node, role, model, turns, estimate, now_iso()))
        self.q("update runs set usage_estimate=usage_estimate+? where id=?", (estimate, run_id))

    def usage_today(self, project: str) -> float:
        day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        r = self.q("select coalesce(sum(u.estimate),0) s from usage_log u join runs r on r.id=u.run_id "
                   "where r.project=? and u.at>=?", (project, day))
        return float(r[0]["s"])

    # ---- leases -----------------------------------------------------------
    def lease_acquire(self, lease_key: str, ticket_key: str, ttl: int = 300) -> bool:
        exp = time.time() + ttl
        with self.lock:
            self.db.execute(
                "insert into leases (lease_key, ticket_key, holder, expires_at) values (?,?,?,?) "
                "on conflict (lease_key) do update set holder=excluded.holder, ticket_key=excluded.ticket_key, "
                "expires_at=excluded.expires_at where leases.expires_at < ? or leases.holder = ?",
                (lease_key, ticket_key, self.holder, exp, time.time(), self.holder))
            r = self.db.execute("select holder from leases where lease_key=?", (lease_key,)).fetchone()
        return bool(r and r["holder"] == self.holder)

    def lease_release(self, lease_key: str):
        self.q("delete from leases where lease_key=? and holder=?", (lease_key, self.holder))

    @contextmanager
    def lease(self, lease_key: str, ticket_key: str, ttl: int = 300):
        """Hold a lease and renew it from a thread while the body runs. Yields False if it is taken."""
        if not self.lease_acquire(lease_key, ticket_key, ttl):
            yield False
            return
        stop = threading.Event()

        def beat():
            while not stop.wait(ttl / 3):
                self.lease_acquire(lease_key, ticket_key, ttl)

        th = threading.Thread(target=beat, daemon=True)
        th.start()
        try:
            yield True
        finally:
            stop.set()
            self.lease_release(lease_key)

    # ---- notes (memory) ---------------------------------------------------
    def note_put(self, project: str, scope: str, role: str | None, text: str, id: str | None = None, source: str = "") -> str:
        id = id or uuid.uuid4().hex[:8]
        self.q("insert into notes (id,project,scope,role,text,source,created_at) values (?,?,?,?,?,?,?) "
               "on conflict (id) do update set text=excluded.text, source=excluded.source",
               (id, project, scope, role, text, source, now_iso()))
        return id

    def note_delete(self, project: str, id: str) -> bool:
        with self.lock:
            return self.db.execute("delete from notes where id=? and (project=? or scope='owner')", (id, project)).rowcount > 0

    def notes(self, project: str, scope: str, role: str | None = None):
        if scope == "owner":
            return self.q("select * from notes where scope='owner' order by created_at desc")
        if scope == "role":
            return self.q("select * from notes where project=? and scope='role' and role=? order by created_at desc", (project, role))
        return self.q("select * from notes where project=? and scope='project' order by created_at desc", (project,))

    def notes_all(self, project: str, role: str | None = None):
        rows = self.q("select * from notes where scope='owner' or project=? order by scope, created_at desc", (project,))
        return [r for r in rows if role is None or r["scope"] != "role" or r["role"] == role]
