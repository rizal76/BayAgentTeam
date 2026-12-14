"""Copy state from a SQLite file into another Store (normally Postgres). Read-only on the source, safe to repeat."""
from __future__ import annotations

import sqlite3

from .store import Store

# What carries over. Leases are transient and graph checkpoints of finished runs are not needed to continue
# (a new ticket pass starts a new thread), so neither is copied.
TABLES = {
    "runs": ["id", "project", "board", "issue_number", "workflow", "thread_id", "status", "wait_until", "started_at", "finished_at", "usage_estimate"],
    "usage_log": ["id", "run_id", "node", "role", "model", "turns", "estimate", "at"],
    "notes": ["id", "project", "scope", "role", "text", "source", "created_at"],
}


def migrate_sqlite(src_path: str, dst: Store, project: str | None = None) -> dict[str, dict[str, int]]:
    """Returns {table: {"found": n, "copied": n}}. Rows already in the target (same id) are left untouched."""
    src = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True)
    src.row_factory = sqlite3.Row
    out: dict[str, dict[str, int]] = {}
    run_ids: set[int] | None = None
    for table, cols in TABLES.items():
        where, args = "", ()
        if project and table == "runs":
            where, args = " where project=?", (project,)
        rows = src.execute(f"select {', '.join(cols)} from {table}{where}", args).fetchall()
        if project and table == "runs":
            run_ids = {r["id"] for r in rows}
        if project and table == "usage_log":
            rows = [r for r in rows if r["run_id"] in (run_ids or set())]
        if project and table == "notes":
            rows = [r for r in rows if r["project"] == project or r["scope"] == "owner"]
        sql = f"insert into {table} ({', '.join(cols)}) values ({', '.join('?' * len(cols))}) on conflict do nothing returning 1"
        copied = sum(len(dst.q(sql, tuple(r[c] for c in cols))) for r in rows)
        out[table] = {"found": len(rows), "copied": copied}
    if dst.kind == "postgres":  # explicit ids were inserted: move the sequences past them
        for table in ("runs", "usage_log"):
            dst.q(f"select setval(pg_get_serial_sequence('{table}', 'id'), greatest((select coalesce(max(id), 0) from {table}), 1))")
    return out
