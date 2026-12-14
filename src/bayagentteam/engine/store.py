"""State: runs, leases, usage log, memory notes. Postgres (shared, multi-machine) or SQLite (one file, dev). ADR 0015."""
from __future__ import annotations

import os
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

# {pk} differs per backend; everything else is shared SQL
SCHEMA = """
create table if not exists runs (
  id {pk}, project text not null, board text not null,
  issue_number bigint not null, workflow text not null, thread_id text not null unique,
  status text not null, wait_until text, started_at text not null, finished_at text,
  usage_estimate double precision not null default 0);
create index if not exists runs_ticket on runs (project, board, issue_number, id desc);
create table if not exists leases (
  lease_key text primary key, ticket_key text not null, holder text not null, expires_at double precision not null);
create table if not exists usage_log (
  id {pk}, run_id bigint not null, node text not null, role text,
  model text, turns integer, estimate double precision, at text not null);
create table if not exists notes (
  id text primary key, project text not null, scope text not null, role text, text text not null,
  source text not null default '', created_at text not null);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def is_postgres(target: str) -> bool:
    return target.startswith(("postgres://", "postgresql://"))


class Store:
    """`target` is a postgres:// URL or a SQLite file path (or ":memory:")."""

    def __init__(self, target: str):
        self.target = target if is_postgres(target) else os.path.expanduser(target)
        self.kind = "postgres" if is_postgres(target) else "sqlite"
        self.lock = threading.RLock()
        self.holder = f"{os.getpid()}-{uuid.uuid4().hex[:6]}"
        if self.kind == "sqlite":
            if self.target != ":memory:":
                os.makedirs(os.path.dirname(self.target), exist_ok=True)
            self.now_s = "(julianday('now') - 2440587.5) * 86400.0"
            self.db = self._connect()
            self.db.executescript(SCHEMA.format(pk="integer primary key autoincrement"))
        else:
            self.now_s = "extract(epoch from clock_timestamp())"  # one clock for every machine sharing the DB
            self.db = self._connect()
            with self.advisory():  # two processes starting together must not race on create table
                self.db.execute(SCHEMA.format(pk="bigserial primary key"))

    def _connect(self):
        if self.kind == "sqlite":
            db = sqlite3.connect(self.target, check_same_thread=False, isolation_level=None)  # autocommit
            db.row_factory = sqlite3.Row
            return db
        import psycopg
        from psycopg.rows import dict_row

        return psycopg.connect(self.target, autocommit=True, row_factory=dict_row)

    @contextmanager
    def advisory(self, key: int = 727274):
        """Cross-process lock for one-time setup (Postgres only; SQLite serialises writes itself)."""
        if self.kind == "sqlite":
            yield
            return
        self.q("select pg_advisory_lock(%s)" % key)
        try:
            yield
        finally:
            self.q("select pg_advisory_unlock(%s)" % key)

    def _connection_lost(self, e: Exception) -> bool:
        if self.kind != "postgres":
            return False
        import psycopg

        return isinstance(e, (psycopg.OperationalError, psycopg.InterfaceError))

    def q(self, sql: str, args: tuple = ()) -> list:
        """Run one statement; SQL is written with ? placeholders for both backends."""
        if self.kind == "postgres":
            sql = sql.replace("?", "%s")
        with self.lock:
            for attempt in (0, 1):
                try:
                    cur = self.db.execute(sql, args)
                    return cur.fetchall() if cur.description else []
                except Exception as e:
                    if attempt == 0 and self._connection_lost(e):
                        self.db = self._connect()  # dropped connection: reconnect once
                        continue
                    raise

    # ---- runs -------------------------------------------------------------
    def run_create(self, project: str, board: str, number: int, workflow: str) -> tuple[int, str]:
        thread = f"{project}:{board}#{number}@{int(time.time() * 1000)}"
        rows = self.q("insert into runs (project, board, issue_number, workflow, thread_id, status, started_at) "
                      "values (?,?,?,?,?,?,?) returning id", (project, board, number, workflow, thread, "running", now_iso()))
        return rows[0]["id"], thread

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
        with self.lock:
            self.q(f"insert into leases (lease_key, ticket_key, holder, expires_at) values (?,?,?,{self.now_s} + ?) "
                   f"on conflict (lease_key) do update set holder=excluded.holder, ticket_key=excluded.ticket_key, "
                   f"expires_at=excluded.expires_at where leases.expires_at < {self.now_s} or leases.holder = ?",
                   (lease_key, ticket_key, self.holder, ttl, self.holder))
            r = self.q("select holder from leases where lease_key=?", (lease_key,))
        return bool(r and r[0]["holder"] == self.holder)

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
        return bool(self.q("delete from notes where id=? and (project=? or scope='owner') returning id", (id, project)))

    def notes(self, project: str, scope: str, role: str | None = None):
        if scope == "owner":
            return self.q("select * from notes where scope='owner' order by created_at desc")
        if scope == "role":
            return self.q("select * from notes where project=? and scope='role' and role=? order by created_at desc", (project, role))
        return self.q("select * from notes where project=? and scope='project' order by created_at desc", (project,))

    def notes_all(self, project: str, role: str | None = None):
        rows = self.q("select * from notes where scope='owner' or project=? order by scope, created_at desc", (project,))
        return [r for r in rows if role is None or r["scope"] != "role" or r["role"] == role]
