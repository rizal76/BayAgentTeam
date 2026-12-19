"""`bayagentteam validate`: check a pack without running anything (LLD 2, LLD 8)."""
from __future__ import annotations

from pathlib import Path

from .core.config import ProjectConfig, find_workflow, load_workflow
from .core.errors import ConfigError
from .core.roles import find_skill, list_role_names, load_role
from .plugins import adapters


def validate(cfg: ProjectConfig) -> tuple[list[str], list[str]]:
    from .engine.compiler import node_registry
    from .engine.context import CHAT_TOOLS

    errs: list[str] = []
    warns: list[str] = []
    reg = adapters()
    for port, name in cfg.adapters.model_dump().items():
        if name not in reg.get(port, {}):
            errs.append(f"adapters.{port}: {name!r} is not registered (have {sorted(reg.get(port, {}))})")
    for k, r in cfg.repos.items():
        if not cfg.expand(r.path).exists():
            errs.append(f"repo {k}: path {r.path} does not exist")
        if not r.test_cmd:
            errs.append(f"repo {k}: no test_cmd (use `true` for repos without tests)")
        if not r.github:
            warns.append(f"repo {k}: no github remote, runs in local-branch mode (no push, no PR)")
    for k in cfg.repo_order:
        if k not in cfg.repos:
            errs.append(f"repo_order names unknown repo {k!r}")
    if cfg.board.mode == "central" and not cfg.board.repo:
        errs.append("board.repo is required in central mode")
    if cfg.missing_env:
        errs.append("environment variables not set: " + ", ".join(cfg.missing_env))
    if cfg.github_token_env and not __import__("os").environ.get(cfg.github_token_env):
        warns.append(f"{cfg.github_token_env} is not set: falling back to the `gh auth login` credential")
    if not cfg.workflows or cfg.workflows[-1].when is not None:
        errs.append("workflows: the last entry must be a default with no `when`")
    if cfg.adapters.tracer == "langfuse":
        errs += [f"tracer langfuse: {k} is not set" for k in ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY") if not __import__("os").environ.get(k)]
    for n, rs in cfg.runtimes.items():
        if rs.type == "openai_compat" and not rs.base_url:
            errs.append(f"runtimes.{n}: base_url is required")
        if rs.api_key_env and not __import__("os").environ.get(rs.api_key_env):
            warns.append(f"runtimes.{n}: {rs.api_key_env} is not set")
    nodes = node_registry()
    roles: dict = {}
    for n in list_role_names(cfg):
        try:
            roles[n] = load_role(cfg, n)
        except ConfigError as e:
            errs.append(str(e))
    for r in roles.values():
        for kname in r.knowledge:
            if kname not in cfg.knowledge:
                errs.append(f"role {r.name}: unknown knowledge source {kname!r}")
        if r.runtime and r.runtime not in cfg.runtimes:
            errs.append(f"role {r.name}: unknown runtime {r.runtime!r} (define it under `runtimes:`)")
        elif r.runtime and cfg.runtimes[r.runtime].type == "openai_compat":
            if r.kind == "worker":
                errs.append(f"role {r.name}: runtime {r.runtime!r} (openai_compat) has no tools, so it can only serve chat roles")
            if r.model in ("sonnet", "opus", "haiku"):
                errs.append(f"role {r.name}: set `model:` to a model name the {r.runtime!r} endpoint serves, not {r.model!r}")
        for s in r.skills:
            if not find_skill(cfg, s):
                errs.append(f"role {r.name}: unknown skill {s!r}")
        if r.kind == "chat" and set(r.tools) - CHAT_TOOLS:
            errs.append(f"role {r.name}: a chat role may only use {sorted(CHAT_TOOLS)}, not {sorted(set(r.tools) - CHAT_TOOLS)}")
        if r.kind == "worker" and not any(rk.kind in r.repo_kinds for rk in cfg.repos.values()):
            warns.append(f"role {r.name}: no repo of kinds {r.repo_kinds}; it can never run in this project")
    for rule in cfg.workflows:
        try:
            wf = load_workflow(find_workflow(cfg, rule.file))
        except ConfigError as e:
            errs.append(str(e))
            continue
        errs += [f"workflow {wf.name}: {e}" for e in _check_workflow(wf, nodes, roles)]
    return errs, warns


def _check_workflow(wf, nodes, roles) -> list[str]:
    errs = []
    names = set(wf.nodes)
    if wf.start not in names:
        errs.append(f"start {wf.start!r} is not a node")
    for n, spec in wf.nodes.items():
        if spec.use not in nodes:
            errs.append(f"node {n}: unknown node type {spec.use!r}")
        if spec.role and spec.role not in roles:
            errs.append(f"node {n}: unknown role {spec.role!r}")
    for e in wf.edges:
        if e.from_ not in names or (e.to not in names and e.to != "END"):
            errs.append(f"edge {e.from_} -> {e.to}: unknown node")
    by = {}
    for e in wf.edges:
        by.setdefault(e.from_, []).append(e)
    for n, spec in wf.nodes.items():
        node = nodes.get(spec.use)
        out = by.get(n, [])
        if not out:
            errs.append(f"node {n}: no outgoing edge")
        elif node and node.outcomes and {e.when for e in out} != set(node.outcomes):
            errs.append(f"node {n}: edges cover {sorted(e.when or '-' for e in out)} but outcomes are {list(node.outcomes)}")
        elif node and not node.outcomes and (len(out) != 1 or out[0].when):
            errs.append(f"node {n}: has no outcomes, so it needs exactly one plain edge")
    seen, todo = set(), [wf.start]
    while todo:
        x = todo.pop()
        if x in seen or x == "END":
            continue
        seen.add(x)
        todo += [e.to for e in by.get(x, [])]
    for n in names - seen:
        errs.append(f"node {n}: unreachable")
    if not any(e.to == "END" for e in wf.edges):
        errs.append("no edge reaches END")
    # the gate rule: every path to open_prs must pass an owner_gate (checked on the reverse: gate must follow open_prs)
    for n, spec in wf.nodes.items():
        if spec.use == "open_prs" and not any(wf.nodes[e.to].use == "owner_gate" for e in by.get(n, []) if e.to in wf.nodes):
            errs.append(f"node {n}: open_prs must be followed by an owner_gate")
    return errs
