"""CLI: the only user interface. The task board and the PR page are the UI (HLD 1)."""
from __future__ import annotations

import argparse
import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

from .core.config import ProjectConfig, load_pack
from .core.errors import BatError, ConfigError
from .core.models import RunRequest

HOME = Path.home() / ".bayagentteam"


def _packs(args) -> list[ProjectConfig]:
    paths = args.pack or []
    if not paths and (HOME / "config.yaml").is_file():
        paths = yaml.safe_load((HOME / "config.yaml").read_text()).get("packs", [])
    if not paths and Path("project.yaml").is_file():
        paths = ["."]
    if not paths:
        sys.exit("no pack: pass --pack <dir>, or list packs in ~/.bayagentteam/config.yaml, or run inside a pack")
    return [load_pack(p) for p in paths]


def _contexts(args):
    from .engine.context import build_context

    return [build_context(cfg, runtime="dry-run" if getattr(args, "dry_run", False) else None) for cfg in _packs(args)]


def cmd_validate(args) -> int:
    from .validate import validate

    bad = 0
    for cfg in _packs(args):
        errs, warns = validate(cfg)
        print(f"{cfg.name}: {'FAIL' if errs else 'ok'}")
        for w in warns:
            print(f"  warn  {w}")
        for e in errs:
            print(f"  error {e}")
        bad += bool(errs)
    return 1 if bad else 0


def cmd_doctor(args) -> int:
    from .engine.context import build_context
    from .validate import validate

    ok = True

    def line(good: bool, text: str):
        nonlocal ok
        ok &= good
        print(("ok    " if good else "FAIL  ") + text)

    for tool in ("git", "gh", "claude"):
        line(bool(shutil.which(tool)), f"{tool} on PATH")
    line(not os.environ.get("ANTHROPIC_API_KEY"), "ANTHROPIC_API_KEY is unset (subscription mode)")
    gh = subprocess.run(["gh", "auth", "status"], capture_output=True, text=True)
    line(gh.returncode == 0, "gh is logged in")
    for cfg in _packs(args):
        errs, warns = validate(cfg)
        line(not errs, f"pack {cfg.name} validates" + (f" ({len(errs)} errors, run `validate`)" if errs else ""))
        ctx = build_context(cfg, runtime="dry-run" if args.dry_run else None)
        st = ctx.ports.runtime.check()
        line(st.ok, f"{cfg.name}: default runtime credential={st.credential} {st.detail}")
        for rname, rt in ctx.ports.runtimes.items():
            st = rt.check()
            line(st.ok, f"{cfg.name}: runtime {rname} credential={st.credential} {st.detail}")
    return 0 if ok else 1


def cmd_migrate_state(args) -> int:
    from .engine.context import open_store
    from .engine.migrate import migrate_sqlite
    from .engine.store import Store

    cfg = _packs(args)[0]
    src = os.path.expanduser(args.source or cfg.settings.db_path)
    dst = Store(args.to) if args.to else open_store(cfg)
    if dst.kind == "sqlite" and os.path.realpath(dst.target) == os.path.realpath(src):
        raise BatError("source and target are the same database")
    if not os.path.isfile(src):
        raise BatError(f"no SQLite file at {src}")
    for table, n in migrate_sqlite(src, dst, None if args.all_projects else cfg.name).items():
        print(f"{table:10} found {n['found']:4}  copied {n['copied']:4}  (already there: {n['found'] - n['copied']})")
    print(f"source {src} was only read; keep it as the rollback copy. Set BAT_DATABASE_URL to use the new database.")
    return 0


def cmd_once(args) -> int:
    from .engine.runner import poll_once

    print(poll_once(_contexts(args)))
    return 0


def cmd_run(args) -> int:
    from .engine.runner import loop

    ctxs = _contexts(args)
    loop(ctxs, min(c.project.settings.poll_seconds for c in ctxs))
    return 0


def cmd_setup(args) -> int:
    for ctx in _contexts(args):
        ctx.ports.task.ensure_setup(ctx.project.board_for())
        print(f"{ctx.project.name}: labels ready on {ctx.project.board_for()}")
    return 0


def cmd_ask(args) -> int:
    ctx = _contexts(args)[0]
    role = ctx.role(args.role)
    res = ctx.run_role("ask", role, args.question, query=args.question)
    print(res.text if res.ok else f"error {res.error}: {res.error_detail}")
    return 0 if res.ok else 1


def cmd_roles(args) -> int:
    from .core.roles import list_role_names, load_role

    for cfg in _packs(args):
        print(f"[{cfg.name}]")
        for n in list_role_names(cfg):
            r = load_role(cfg, n)
            print(f"  {n:14} {r.kind:7} layer={r.layer:8} model={r.model:7} repo_kinds={r.repo_kinds} skills={r.skills}")
    return 0


def cmd_tickets(args) -> int:
    for ctx in _contexts(args):
        for r in ctx.store.run_list(ctx.project.name):
            print(f"{r['project']} {r['board']}#{r['issue_number']:<4} {r['workflow']:8} {r['status']:8} usage≈{r['usage_estimate']:.3f} {r['started_at']}")
    return 0


def cmd_ticket_new(args) -> int:
    ctx = _contexts(args)[0]
    cfg = ctx.project
    ctx.ports.task.ensure_setup(cfg.board_for())
    t = ctx.ports.task.create(cfg.name, cfg.board_for(), args.title, args.body, ["agent:ready", *(args.labels or [])])
    print(t.url)
    return 0


def cmd_memory(args) -> int:
    ctx = _contexts(args)[0]
    if args.action == "list":
        for r in ctx.store.notes_all(ctx.project.name, args.role):
            print(f"{r['id']:14} {r['scope']:8} {r['role'] or '-':12} {r['text']}")
    elif args.action == "forget":
        print("forgot" if ctx.store.note_delete(ctx.project.name, args.id) else "no such note")
    elif args.action == "seed":
        print(f"seeded {ctx.memory.seed(ctx.project.root / 'memory-seed')} notes")
    return 0


def cmd_init(args) -> int:
    d = Path(args.dir)
    for sub in ("roles", "workflows", "conventions", "knowledge", "memory-seed"):
        (d / sub).mkdir(parents=True, exist_ok=True)
    (d / "project.yaml").write_text(yaml.safe_dump({
        "name": args.name, "owner": {"github_logins": [args.owner]}, "board": {"mode": "central", "repo": args.board},
        "settings": {"work_root": "~/agent-work", "db_path": "~/.bayagentteam/state.db"},
        "repos": {"app": {"github": None, "kind": "service", "path": "~/code/app", "base": "main", "test_cmd": "true"}},
        "workflows": [{"file": "sdlc"}]}, sort_keys=False))
    (d / ".gitignore").write_text(".env\n")
    (d / ".env.example").write_text("# GITHUB_TOKEN_X=  # fine-grained token for this project's repos only\n")
    print(f"pack created in {d}. Edit project.yaml, then: bayagentteam validate --pack {d}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="bayagentteam", description="BayAgentTeam: a team of AI agents behind a human review gate")
    ap.add_argument("--pack", action="append", help="project pack folder (repeatable)")
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add(name, fn, **kw):
        p = sub.add_parser(name, **kw)
        p.set_defaults(fn=fn)
        return p

    add("validate", cmd_validate)
    add("doctor", cmd_doctor).add_argument("--dry-run", action="store_true")
    add("setup", cmd_setup)
    for n, fn in (("once", cmd_once), ("run", cmd_run)):
        add(n, fn).add_argument("--dry-run", action="store_true", help="no model calls: smoke-test the wiring")
    p = add("ask", cmd_ask)
    p.add_argument("role")
    p.add_argument("question")
    p.add_argument("--dry-run", action="store_true")
    p = add("migrate-state", cmd_migrate_state)
    p.add_argument("--from", dest="source", help="SQLite file (default: the pack's settings.db_path)")
    p.add_argument("--to", help="postgres:// URL (default: BAT_DATABASE_URL / settings.database_url)")
    p.add_argument("--all-projects", action="store_true", help="copy every project in the file, not just this pack's")
    add("roles", cmd_roles)
    add("tickets", cmd_tickets)
    p = add("ticket-new", cmd_ticket_new)
    p.add_argument("title")
    p.add_argument("--body", default="")
    p.add_argument("--labels", nargs="*")
    p = add("memory", cmd_memory)
    p.add_argument("action", choices=["list", "forget", "seed"])
    p.add_argument("id", nargs="?")
    p.add_argument("--role")
    p = add("init", cmd_init)
    p.add_argument("dir")
    p.add_argument("--name", required=True)
    p.add_argument("--owner", required=True, help="your GitHub login")
    p.add_argument("--board", required=True, help="owner/repo that holds the tickets")

    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        return args.fn(args)
    except ConfigError as e:
        print(f"config error: {e}", file=sys.stderr)
        return 2
    except BatError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
