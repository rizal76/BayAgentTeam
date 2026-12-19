"""ClaudeRuntime on the Claude Code CLI, signed in with the owner's subscription (ADR 0002).

Hermetic by default: the run ignores the owner's user-level hooks, plugins, skills and MCP servers.
That cut a trivial call from ~166k to ~3k tokens in the first spike (ADR 0002).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from datetime import datetime, timedelta, timezone

from ..core.config import ProjectConfig
from ..core.errors import RateLimited
from ..core.models import AuthStatus, RunRequest, RunResult

HERMETIC = ["--setting-sources", "project", "--disable-slash-commands", "--strict-mcp-config", "--no-session-persistence"]
_RATE = re.compile(r"usage limit|rate.?limit|limit reached|hit your [\w -]*limit|429|overloaded|too many requests", re.I)  # "You've hit your 5-hour limit"
_AUTH = re.compile(r"not logged in|please run /login|invalid api key|authentication|oauth token|credentials", re.I)
_EXPIRED = re.compile(r"expired|revoked", re.I)
# The runner needs these; the agents it launches (and the shell commands they run) must not see them.
# An API key would also bypass the subscription.
# Runner-only secrets: setup/test commands see them, agent processes do not (NODE_AUTH_TOKEN is often a whole gh token).
PRIVATE_ENV = {"ANTHROPIC_API_KEY", "BAT_DATABASE_URL", "LANGFUSE_SECRET_KEY", "NODE_AUTH_TOKEN"}


class ClaudeCli:
    def __init__(self, cfg: ProjectConfig, binary: str = "claude", spec=None):
        self.cfg, self.bin = cfg, binary
        self.extra_env = dict(spec.env if spec else cfg.runtime.env)  # e.g. ANTHROPIC_BASE_URL, CLAUDE_CODE_USE_BEDROCK

    def _env(self) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if k not in PRIVATE_ENV} | self.extra_env
        if self.extra_env and "CLAUDE_CONFIG_DIR" not in self.extra_env:
            # Another endpoint must never receive the owner's stored subscription login: the CLI prefers it over an API key.
            d = self.cfg.expand(self.cfg.settings.work_root) / self.cfg.name / "claude-config-gateway"
            d.mkdir(parents=True, exist_ok=True)
            env["CLAUDE_CONFIG_DIR"] = str(d)
        tok = self.cfg.auth.oauth_token_env
        if tok and os.environ.get(tok):
            env["CLAUDE_CODE_OAUTH_TOKEN"] = os.environ[tok]
        return env

    def _argv(self, req: RunRequest) -> list[str]:
        a = [self.bin, "-p", req.prompt, "--output-format", "json", "--model", req.model, "--max-turns", str(req.max_turns), *HERMETIC]
        if req.system:
            a += ["--append-system-prompt", req.system]
        if req.schema_:
            a += ["--json-schema", json.dumps(req.schema_)]
        if req.tools:
            a += ["--tools", ",".join(t.split("(")[0] for t in req.tools), "--allowedTools", *req.tools, "--permission-mode", "acceptEdits"]
        else:
            a += ["--tools", ""]  # chat roles have no tools at all
        if req.deny:
            a += ["--disallowedTools", *req.deny]
        for d in req.add_dirs:
            a += ["--add-dir", d]
        return a

    def run(self, req: RunRequest) -> RunResult:
        try:
            p = subprocess.run(self._argv(req), cwd=req.cwd, env=self._env(), capture_output=True, text=True,
                               timeout=req.timeout_s, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            return RunResult(ok=False, error="timeout", error_detail=f"after {req.timeout_s}s")
        try:
            d = json.loads(p.stdout)
        except json.JSONDecodeError:
            return self._fail(p.stdout + p.stderr, "crashed")
        text = d.get("result") or ""
        res = RunResult(ok=not d.get("is_error"), text=text, data=d.get("structured_output"), session_id=d.get("session_id", ""),
                        turns=d.get("num_turns", 0), usage=d.get("usage") or {}, cost_estimate=d.get("total_cost_usd"))
        if d.get("is_error") or d.get("subtype", "success") != "success":
            sub = d.get("subtype", "")
            code = "max_turns" if "max_turns" in sub else "schema_invalid" if "structured" in sub else None
            return self._fail(text or sub, code, res)
        if req.schema_ and res.data is None:
            return self._fail("no structured output", "schema_invalid", res)
        return res

    def _fail(self, detail: str, code: str | None, res: RunResult | None = None) -> RunResult:
        code = code or ("rate_limited" if _RATE.search(detail) else
                        ("auth_expired" if _EXPIRED.search(detail) else "auth_missing") if _AUTH.search(detail) else "crashed")
        out = res or RunResult(ok=False)
        out.ok, out.error, out.error_detail = False, code, detail.strip()[-600:]
        if code == "rate_limited":
            raise RateLimited(datetime.now(timezone.utc) + timedelta(minutes=self.cfg.runtime.rate_limit_wait_minutes), detail[-200:])
        return out

    def check(self) -> AuthStatus:
        if os.environ.get("ANTHROPIC_API_KEY") and not self.extra_env:
            return AuthStatus(ok=False, credential="api_key", detail="ANTHROPIC_API_KEY is set; unset it to stay on the subscription")
        tok = self.cfg.auth.oauth_token_env
        cred = "gateway" if self.extra_env else "oauth_token" if tok and os.environ.get(tok) else "subscription"
        if self.extra_env:  # a gateway has no `claude auth login`: the probe call below is the check
            r = subprocess.CompletedProcess([], 0, "gateway", "")
        else:
            r = subprocess.run([self.bin, "auth", "status", "--text"], capture_output=True, text=True, env=self._env(), timeout=60)
        detail = (r.stdout + r.stderr).strip().splitlines()[:1]  # first line only: later lines hold the account email
        if r.returncode and cred == "subscription":
            return AuthStatus(ok=False, credential="none", detail="not logged in: run `claude auth login`. " + " ".join(detail))
        res = self.run(RunRequest(role="doctor", prompt="Reply with the word ok.", cwd=os.getcwd(), model="haiku", max_turns=2))
        return AuthStatus(ok=res.ok, credential=cred, detail=(" ".join(detail) if res.ok else res.error_detail or res.error or ""))
