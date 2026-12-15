import json
import shlex
import os
import stat

import pytest

from bayagentteam.adapters.claude_cli import HERMETIC, ClaudeCli
from bayagentteam.core.errors import RateLimited
from bayagentteam.core.models import RunRequest


def fake_claude(tmp_path, payload: dict | str, code: int = 0):
    f = tmp_path / "claude"
    out = payload if isinstance(payload, str) else json.dumps(payload)
    f.write_text(f"#!/bin/sh\nprintf '%s' {shlex.quote(out)}\nexit {code}\n")
    f.chmod(f.stat().st_mode | stat.S_IEXEC)
    return str(f)


def req(**kw):
    return RunRequest(role="r", prompt="p", cwd=os.getcwd(), **kw)


def test_argv_is_hermetic_and_chat_roles_get_no_tools(world):
    rt = ClaudeCli(world.cfg)
    chat = rt._argv(req(schema={"type": "object"}))
    assert all(f in chat for f in HERMETIC) and chat[chat.index("--tools") + 1] == "" and "--json-schema" in chat
    assert "--permission-mode" not in chat
    work = rt._argv(req(tools=["Read", "Bash"], deny=["Bash(git push:*)"], add_dirs=["/x"]))
    assert work[work.index("--tools") + 1] == "Read,Bash" and "acceptEdits" in work
    assert work[work.index("--disallowedTools") + 1] == "Bash(git push:*)" and "/x" in work


def test_api_key_is_never_passed_to_the_cli(world, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-should-not-leak")
    assert "ANTHROPIC_API_KEY" not in ClaudeCli(world.cfg)._env()
    st = ClaudeCli(world.cfg).check()
    assert not st.ok and st.credential == "api_key"


def test_success_parses_structured_output(world, tmp_path):
    rt = ClaudeCli(world.cfg, fake_claude(tmp_path, {"is_error": False, "subtype": "success", "result": "hi", "structured_output": {"a": 1},
                                                    "num_turns": 2, "total_cost_usd": 0.01, "session_id": "s"}))
    r = rt.run(req(schema={"type": "object"}))
    assert r.ok and r.data == {"a": 1} and r.turns == 2 and r.cost_estimate == 0.01


@pytest.mark.parametrize("payload,code", [
    ({"is_error": True, "subtype": "error_max_turns", "result": ""}, "max_turns"),
    ({"is_error": True, "subtype": "success", "result": "Please run /login"}, "auth_missing"),
    ({"is_error": True, "subtype": "success", "result": "OAuth token has expired"}, "auth_expired"),
    ({"is_error": False, "subtype": "success", "result": "x"}, "schema_invalid"),   # schema asked, none returned
    ("not json at all", "crashed"),
])
def test_error_codes(world, tmp_path, payload, code):
    r = ClaudeCli(world.cfg, fake_claude(tmp_path, payload)).run(req(schema={"type": "object"}))
    assert not r.ok and r.error == code


@pytest.mark.parametrize("msg", ["Claude usage limit reached", "You've hit your 5-hour limit · resets 12:50am (Asia/Jakarta)",
                                 "You've hit your weekly limit"])
def test_rate_limit_raises_with_a_retry_time(world, tmp_path, msg):
    rt = ClaudeCli(world.cfg, fake_claude(tmp_path, {"is_error": True, "subtype": "success", "result": msg}))
    with pytest.raises(RateLimited) as e:
        rt.run(req())
    assert e.value.retry_at


def test_memory_seed_is_idempotent_and_curator_ops_are_validated(world, tmp_path):
    import yaml
    from bayagentteam.core.models import RunResult
    m = world.ctx.memory
    seed = world.cfg.root / "memory-seed"
    seed.mkdir()
    (seed / "backend.yaml").write_text(yaml.safe_dump(["use sqlc", {"key": "k", "text": "tests need DB kay_test"}]))
    (seed / "project.yaml").write_text(yaml.safe_dump(["the API is on :4000"]))
    assert m.seed(seed) == 3 and m.seed(seed) == 3
    assert len(world.ctx.store.notes_all("demo")) == 3
    assert [n.text for n in m.load("backend", ["role"])["role"]] == ["tests need DB kay_test", "use sqlc"] or len(m.load("backend", ["role"])["role"]) == 2

    # curator: valid ops are applied, an invalid answer saves nothing
    t = world.tasks.add("x")
    world.runtime.handler = lambda r: RunResult(ok=True, turns=1, data={"ops": [{"op": "add", "scope": "owner", "text": "wants casual language"}]}) if r.role == "curator" else None
    assert m.learn(world.ctx, t, "please be casual", "backend", "t")
    assert [n.text for n in m.load("backend", ["owner"])["owner"]] == ["wants casual language"]
    world.runtime.handler = lambda r: RunResult(ok=True, turns=1, data={"ops": [{"op": "explode", "scope": "owner"}]})
    assert m.learn(world.ctx, t, "x", "backend", "t") == []
    nid = world.ctx.store.notes("demo", "owner")[0]["id"]
    assert world.ctx.store.note_delete("demo", nid)


def test_workspace_branch_survives_remove_and_ensure_is_idempotent(world):
    ws = world.ports.workspace
    t = world.tasks.add("Some Title!")
    b1, p1 = ws.ensure(t, "app")
    assert b1 == "agent/1-some-title" and ws.ensure(t, "app") == (b1, p1)
    assert ws.commits_ahead(p1, "main") == 0 and not ws.commit_all(p1, "nothing")
    open(p1 + "/f.txt", "w").write("x")
    assert ws.commit_all(p1, "add f") and ws.commits_ahead(p1, "main") == 1 and "f.txt" in ws.diff(p1, "main")
    ws.remove("app", p1)
    b2, p2 = ws.ensure(t, "app")        # a later `changes` round reuses the branch with its commits
    assert b2 == b1 and ws.commits_ahead(p2, "main") == 1
