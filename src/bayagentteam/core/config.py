"""Project pack loading. A pack is data only: project.yaml, workflows/*.yaml, roles/*.md."""
from __future__ import annotations

import os
import re
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field

from .errors import ConfigError

_ENV = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def expand_env(text: str, env: dict[str, str] | None = None) -> tuple[str, list[str]]:
    """Replace ${VAR}. Returns the text and the names that were not set (left as written)."""
    env = os.environ if env is None else env
    missing: list[str] = []

    def sub(m: re.Match) -> str:
        if m.group(1) in env:
            return env[m.group(1)]
        missing.append(m.group(1))
        return m.group(0)

    return _ENV.sub(sub, text), missing


class Owner(BaseModel):
    github_logins: list[str]


class Auth(BaseModel):
    mode: str = "subscription"  # subscription | api_key (keeps ANTHROPIC_API_KEY for the CLI: metered, or a gateway key)
    oauth_token_env: str | None = None


class Adapters(BaseModel):
    task_backend: str = "github"
    code_host: str = "github"
    workspace: str = "git-worktree"
    runtime: str = "claude_cli"
    notifier: str = "ticket-comment"
    tracer: str = "jsonl"


class Settings(BaseModel):
    poll_seconds: int = 45
    work_root: str = "~/agent-work"
    db_path: str = "~/.bayagentteam/state.db"  # SQLite file, used when no database_url
    database_url: str | None = None  # postgres://user:pass@host/db; BAT_DATABASE_URL overrides it
    default_model: str = "sonnet"
    agent_name: str = "BayAgentTeam"
    agent_email: str = "bayagentteam-bot@users.noreply.github.com"


class RuntimeCfg(BaseModel):
    max_parallel: int = 1
    rate_limit_wait_minutes: int = 30
    env: dict[str, str] = {}  # extra environment for the Claude Code CLI, e.g. ANTHROPIC_BASE_URL to reach a gateway


class RuntimeSpec(BaseModel):
    """A named runtime a role can pick with `runtime: <name>`."""
    type: str = "openai_compat"  # openai_compat | claude_cli
    base_url: str | None = None  # openai_compat
    api_key_env: str | None = None  # name of the env var that holds the key
    timeout_s: int = 600
    env: dict[str, str] = {}  # claude_cli


class Limits(BaseModel):
    max_attempts: int = 3
    worker_max_turns: int = 40
    max_usage_per_ticket: float | None = None  # client-side estimate in USD, None = no cap
    test_timeout_s: int = 900


class Board(BaseModel):
    mode: str = "central"  # central | per_repo
    repo: str | None = None


class Repo(BaseModel):
    github: str | None = None  # owner/name. None = local-branch mode (no push, no PR)
    kind: str
    path: str
    base: str = "main"
    setup_cmd: str | None = None
    test_cmd: str | None = None
    contract: str | None = None


class WorkflowRule(BaseModel):
    file: str
    when: dict[str, list[str]] | None = None


class MemoryCfg(BaseModel):
    extract_on: list[str] = ["changes"]


class ProjectConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    owner: Owner
    auth: Auth = Auth()
    adapters: Adapters = Adapters()
    settings: Settings = Settings()
    runtime: RuntimeCfg = RuntimeCfg()
    runtimes: dict[str, RuntimeSpec] = {}
    limits: Limits = Limits()
    board: Board = Board()
    github_token_env: str | None = None
    repos: dict[str, Repo]
    repo_order: list[str] = []
    workflows: list[WorkflowRule] = [WorkflowRule(file="sdlc")]
    risky_labels: list[str] = ["risky"]  # these tickets also pause at a gate after the plan
    mcp: dict = {}
    knowledge: dict[str, dict] = {}
    memory: MemoryCfg = MemoryCfg()
    # filled by the loader, not by the file
    root: Path = Field(default=Path("."), exclude=True)
    missing_env: list[str] = Field(default_factory=list, exclude=True)

    def board_for(self, repo_key: str | None = None) -> str:
        if self.board.mode == "central":
            if not self.board.repo:
                raise ConfigError("board.repo is required in central mode")
            return self.board.repo
        repo = self.repos[repo_key] if repo_key else next(iter(self.repos.values()))
        if not repo.github:
            raise ConfigError("per_repo board needs repos.<key>.github")
        return repo.github

    def expand(self, p: str) -> Path:
        return Path(os.path.expanduser(p))


class NodeSpec(BaseModel):
    model_config = ConfigDict(extra="allow")
    use: str
    role: str | None = None


class Edge(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    from_: str = Field(alias="from")
    to: str
    when: str | None = None


class WorkflowConfig(BaseModel):
    name: str
    start: str
    nodes: dict[str, NodeSpec]
    edges: list[Edge]


def load_pack(root: str | Path, env: dict[str, str] | None = None) -> ProjectConfig:
    root = Path(root).expanduser().resolve()
    f = root / "project.yaml"
    if not f.is_file():
        raise ConfigError(f"no project.yaml in {root}")
    text, missing = expand_env(f.read_text(), env)
    try:
        cfg = ProjectConfig.model_validate(yaml.safe_load(text))
    except Exception as e:  # pydantic and yaml errors both read fine as text
        raise ConfigError(f"{f}: {e}") from e
    cfg.root, cfg.missing_env = root, sorted(set(missing))
    return cfg


def load_workflow(path: Path) -> WorkflowConfig:
    try:
        return WorkflowConfig.model_validate(yaml.safe_load(path.read_text()))
    except Exception as e:
        raise ConfigError(f"{path}: {e}") from e


def find_workflow(cfg: ProjectConfig, name: str) -> Path:
    for base in (cfg.root / "workflows", Path.home() / ".bayagentteam/library/workflows", _builtin() / "workflows"):
        for ext in ("yaml", "yml"):
            if (base / f"{name}.{ext}").is_file():
                return base / f"{name}.{ext}"
    raise ConfigError(f"workflow {name!r} not found in pack, user library or built-in library")


def _builtin() -> Path:
    return Path(__file__).resolve().parent.parent / "library"
