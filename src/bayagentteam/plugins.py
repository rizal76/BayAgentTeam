"""Adapter and node registry. Built-ins first, then entry points (groups bayagentteam.adapters, bayagentteam.nodes)."""
from __future__ import annotations

from importlib.metadata import entry_points

from .core.config import ProjectConfig


def _builtin_adapters() -> dict[str, dict[str, object]]:
    from .adapters.claude_cli import ClaudeCli
    from .adapters.dryrun import DryRunRuntime
    from .adapters.git_workspace import GitWorkspace
    from .adapters.github import GithubCode, GithubTasks, TicketCommentNotifier
    from .adapters.langfuse import LangfuseTracer
    from .adapters.openai_compat import OpenAICompat
    from .adapters.tracing import JsonlTracer, NullTracer

    return {
        "task_backend": {"github": GithubTasks},
        "code_host": {"github": GithubCode},
        "workspace": {"git-worktree": GitWorkspace},
        "runtime": {"claude_cli": ClaudeCli, "openai_compat": OpenAICompat, "dry-run": DryRunRuntime},
        "notifier": {"ticket-comment": TicketCommentNotifier},
        "tracer": {"jsonl": JsonlTracer, "langfuse": LangfuseTracer, "none": NullTracer},
    }


def adapters() -> dict[str, dict[str, object]]:
    reg = _builtin_adapters()
    for ep in entry_points(group="bayagentteam.adapters"):  # entry point name: "<port>:<name>"
        port, _, name = ep.name.partition(":")
        reg.setdefault(port, {})[name] = ep.load()
    return reg


def extra_nodes() -> dict[str, object]:
    return {ep.name: ep.load() for ep in entry_points(group="bayagentteam.nodes")}


def build_ports(cfg: ProjectConfig, runtime_override: str | None = None):
    from .core.ports import Ports

    reg, a = adapters(), cfg.adapters
    task = reg["task_backend"][a.task_backend](cfg)
    return Ports(
        task=task, code=reg["code_host"][a.code_host](cfg), workspace=reg["workspace"][a.workspace](cfg),
        runtime=reg["runtime"][runtime_override or a.runtime](cfg),
        notifier=reg["notifier"][a.notifier](cfg, task), tracer=reg["tracer"][a.tracer](cfg),
        runtimes={} if runtime_override else {n: reg["runtime"][s.type](cfg, spec=s) for n, s in cfg.runtimes.items()})
