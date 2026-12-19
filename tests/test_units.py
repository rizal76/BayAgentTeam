from pathlib import Path

import pytest

from bayagentteam.adapters.github import MARK, parse_commands
from bayagentteam.core.config import expand_env, load_pack
from bayagentteam.core.errors import ConfigError
from bayagentteam.core.models import Decision
from bayagentteam.core.prompts import assemble
from bayagentteam.core.roles import load_role, load_skills
from bayagentteam.engine.decisions import settle
from bayagentteam.validate import _check_workflow, validate


def c(body, user="owner", at="2026-01-01T00:00:10+00:00"):
    return {"user": {"login": user}, "body": body, "created_at": at}


def test_parse_commands_rules():
    cs = [c("/approve", user="stranger"), c(f"/approve\n{MARK}key=x -->"), c("/approve", at="2026-01-01T00:00:00+00:00"),
          c("lgtm"), c("/Changes fix the name\nand the docs"), c("/approve")]
    ds = parse_commands(cs, ["Owner"], "2026-01-01T00:00:05+00:00", "api")
    assert [(d.kind, d.feedback) for d in ds] == [("changes", "fix the name\nand the docs"), ("approve", "")]
    assert all(d.repo == "api" for d in ds)


def D(kind, repo=None, at="1", fb=""):
    return Decision(kind=kind, repo=repo, feedback=fb, by="o", at=at)


def test_settle():
    assert settle([], ["a"]) is None
    assert settle([D("approve", "a")], ["a", "b"]) is None                 # one of two PRs approved: keep waiting
    assert settle([D("approve", "a"), D("approve", "b")], ["a", "b"]) == {"*": {"kind": "approve", "feedback": ""}}
    assert settle([D("approve")], ["a", "b"])["*"]["kind"] == "approve"    # ticket-level approve
    assert settle([D("approve", "a"), D("changes", "b", fb="x")], ["a", "b"]) == {"b": {"kind": "changes", "feedback": "x"}}
    assert settle([D("changes", "a", "1"), D("approve", "a", "2")], ["a"])["*"]["kind"] == "approve"   # latest wins
    assert settle([D("approve"), D("reject", "a")], ["a"])["*"]["kind"] == "reject"


def test_expand_env():
    assert expand_env("a ${X} ${Y}", {"X": "1"}) == ("a 1 ${Y}", ["Y"])


def _pack(tmp_path, roles=None, project_extra=""):
    (tmp_path / "roles").mkdir(exist_ok=True)
    for n, t in (roles or {}).items():
        (tmp_path / "roles" / f"{n}.md").write_text(t)
    (tmp_path / "project.yaml").write_text(
        f"name: p\nowner: {{github_logins: [o]}}\nboard: {{repo: o/b}}\nrepos:\n  app: {{kind: service, path: {tmp_path}, test_cmd: 'true'}}\n{project_extra}")
    return load_pack(tmp_path)


def test_role_extends_overrides_library_role_and_appends_lists(tmp_path):
    cfg = _pack(tmp_path, {"backend": "---\nname: backend\nextends: backend\n+knowledge: [docs]\nmodel: opus\n---\nAlso follow our error guide."},
                project_extra="knowledge:\n  docs: {type: markdown, path: knowledge}\n")
    r = load_role(cfg, "backend")
    assert r.layer == "pack" and r.model == "opus" and r.knowledge == ["docs"]
    assert r.repo_kinds == ["service"]                      # inherited from the library role
    assert r.prompt.startswith("You are a senior backend engineer") and r.prompt.endswith("Also follow our error guide.")


def test_role_extends_cycle_is_reported(tmp_path):
    cfg = _pack(tmp_path, {"a": "---\nname: a\nextends: b\nkind: chat\n---\nx", "b": "---\nname: b\nextends: a\nkind: chat\n---\ny"})
    with pytest.raises(ConfigError, match="cycle"):
        load_role(cfg, "a")


def test_builtin_sdlc_validates(tmp_path):
    errs, warns = validate(_pack(tmp_path))
    assert errs == [], errs


def test_validate_catches_graph_problems(tmp_path):
    from bayagentteam.core.config import WorkflowConfig
    from bayagentteam.engine.compiler import node_registry

    wf = WorkflowConfig.model_validate({"name": "w", "start": "a", "nodes": {
        "a": {"use": "pick_step"}, "b": {"use": "open_prs"}, "orphan": {"use": "finish"}},
        "edges": [{"from": "a", "to": "b", "when": "step"}, {"from": "b", "to": "END"}]})
    errs = _check_workflow(wf, node_registry(), {})
    text = "\n".join(errs)
    assert "orphan: unreachable" in text
    assert "edges cover ['step']" in text                       # none_left is not routed
    assert "open_prs must be followed by an owner_gate" in text


def test_example_pack_validates(tmp_path, monkeypatch):
    monkeypatch.setenv("HELLO_APP_PATH", str(tmp_path))
    errs, _ = validate(load_pack(Path(__file__).parent.parent / "examples/hello-pack"))
    assert errs == []


def test_role_loads_only_its_own_skills_and_missing_skill_fails_validation(tmp_path):
    cfg = _pack(tmp_path, {"backend": "---\nname: backend\nextends: backend\nskills: [anti-slop]\n---\nx"})
    (tmp_path / "skills/anti-slop").mkdir(parents=True)
    (tmp_path / "skills/anti-slop/SKILL.md").write_text("---\nname: anti-slop\ndescription: d\n---\nNo purple gradients.")
    role = load_role(cfg, "backend")
    sk = load_skills(cfg, role)
    assert sk[0][0] == "anti-slop" and sk[0][1] == "No purple gradients." and sk[0][2] == (tmp_path / "skills/anti-slop").resolve()
    text = assemble(role, cfg.root, {}, [], sk)
    assert "## Skill: anti-slop" in text and "description: d" not in text
    assert "## Skill" not in assemble(load_role(cfg, "qa"), cfg.root, {}, [], [])  # other roles stay lean
    (tmp_path / "skills/anti-slop/SKILL.md").unlink()
    assert any("unknown skill 'anti-slop'" in e for e in validate(cfg)[0])


def test_repo_paths_point_at_the_tickets_own_worktrees(world):
    env = world.ctx.env_for_repos([{"repo": "app", "worktree": "/w/t1/app"}, {"repo": "app", "id": "x"}])
    assert env["BAT_REPO_PATH_APP"] == "/w/t1/app"
    assert world.ctx.env_for_repos()["BAT_REPO_PATH_APP"] == str(world.cfg.expand(world.cfg.repos["app"].path))
