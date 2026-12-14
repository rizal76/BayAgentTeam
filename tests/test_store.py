"""Store behaviour on both backends. The Postgres cases run when BAT_TEST_DATABASE_URL is set."""
import os
import time

import pytest

from bayagentteam.engine.store import Store
from tests.conftest import fresh_db_target

needs_pg = pytest.mark.skipif(not os.environ.get("BAT_TEST_DATABASE_URL"), reason="BAT_TEST_DATABASE_URL not set")


@pytest.fixture(params=["sqlite", pytest.param("postgres", marks=needs_pg)])
def target(request, tmp_path):
    if request.param == "sqlite":
        return str(tmp_path / "s.db")
    return fresh_db_target("unused")


def test_runs_notes_and_usage_roundtrip(target):
    s = Store(target)
    rid, thread = s.run_create("p", "o/b", 7, "sdlc")
    assert s.run_latest("p", "o/b", 7)["thread_id"] == thread
    s.usage_add(rid, "plan", "tech_lead", "sonnet", 3, 0.25)
    s.run_set(rid, "done")
    row = s.run_latest("p", "o/b", 7)
    assert row["status"] == "done" and row["finished_at"] and abs(row["usage_estimate"] - 0.25) < 1e-9
    assert abs(s.usage_today("p") - 0.25) < 1e-9
    nid = s.note_put("p", "project", None, "uses pnpm")
    assert [n["text"] for n in s.notes("p", "project")] == ["uses pnpm"]
    assert s.note_delete("p", nid) and not s.note_delete("p", nid)


def test_state_survives_reopening(target):
    Store(target).run_create("p", "o/b", 1, "sdlc")
    assert Store(target).run_latest("p", "o/b", 1) is not None


def test_lease_is_exclusive_between_holders_and_expires(target):
    a, b = Store(target), Store(target)
    assert a.lease_acquire("k", "t", ttl=60)
    assert not b.lease_acquire("k", "t", ttl=60)           # held by a
    assert a.lease_acquire("k", "t", ttl=60)               # a may renew
    a.lease_release("k")
    assert b.lease_acquire("k", "t", ttl=1)
    time.sleep(1.2)
    assert a.lease_acquire("k", "t", ttl=60)               # b's lease ran out, a takes over


@needs_pg
def test_postgres_reconnects_after_the_server_drops_the_connection():
    s = Store(fresh_db_target("unused"))
    import psycopg

    with psycopg.connect(os.environ["BAT_TEST_DATABASE_URL"], autocommit=True) as admin:
        admin.execute("select pg_terminate_backend(pid) from pg_stat_activity where pid = %s", (s.db.info.backend_pid,))
    assert s.run_create("p", "o/b", 2, "sdlc")[0]


def test_migrate_sqlite_copies_state_once_and_keeps_ids_moving(target, tmp_path):
    from bayagentteam.engine.migrate import migrate_sqlite

    src = Store(str(tmp_path / "old.db"))
    rid, thread = src.run_create("kay", "o/b", 4, "sdlc")
    src.usage_add(rid, "plan", "tech_lead", "sonnet", 2, 0.5)
    src.run_set(rid, "done")
    src.run_create("other", "o/b", 1, "sdlc")
    src.note_put("kay", "role", "coach", "answer from the book", id="n1")
    dst = Store(target)
    first = migrate_sqlite(str(tmp_path / "old.db"), dst, project="kay")
    assert first == {"runs": {"found": 1, "copied": 1}, "usage_log": {"found": 1, "copied": 1}, "notes": {"found": 1, "copied": 1}}
    again = migrate_sqlite(str(tmp_path / "old.db"), dst, project="kay")
    assert all(v["copied"] == 0 for v in again.values())                              # safe to repeat
    row = dst.run_latest("kay", "o/b", 4)
    assert row["thread_id"] == thread and row["status"] == "done" and abs(row["usage_estimate"] - 0.5) < 1e-9
    assert dst.run_latest("other", "o/b", 1) is None                                   # other projects stay out
    assert dst.run_create("kay", "o/b", 5, "sdlc")[0] > rid                            # sequence moved past the copied ids
    assert [n["text"] for n in dst.notes("kay", "role", "coach")] == ["answer from the book"]
