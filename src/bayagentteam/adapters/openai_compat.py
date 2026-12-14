"""Runtime for any OpenAI-compatible /chat/completions endpoint: OpenAI, Azure, OpenRouter, vLLM, LM Studio, Ollama, LiteLLM.

Chat roles only (plan, review, coach...): no tools, so it cannot edit a worktree. For workers on other models point the
Claude Code runtime at a gateway instead (runtime.env / runtimes.<name>.env, ADR 0017). Uses urllib: no extra dependency.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

from ..core.config import ProjectConfig, RuntimeSpec
from ..core.errors import ConfigError, RateLimited
from ..core.models import AuthStatus, RunRequest, RunResult


class OpenAICompat:
    def __init__(self, cfg: ProjectConfig, spec: RuntimeSpec | None = None):
        if not spec or not spec.base_url:
            raise ConfigError("runtime openai_compat needs base_url (runtimes.<name>.base_url)")
        self.cfg, self.spec, self.base = cfg, spec, spec.base_url.rstrip("/")

    def _call(self, path: str, body: dict | None, timeout: int):
        key = os.environ.get(self.spec.api_key_env or "")
        headers = {"Content-Type": "application/json", **({"Authorization": f"Bearer {key}"} if key else {})}
        req = urllib.request.Request(self.base + path, json.dumps(body).encode() if body is not None else None, headers,
                                     method="POST" if body is not None else "GET")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())

    def run(self, req: RunRequest) -> RunResult:
        if req.tools:
            return RunResult(ok=False, error="tool_denied", error_detail="openai_compat has no tools: use it for chat roles, or a gateway for workers")
        msgs = ([{"role": "system", "content": req.system}] if req.system else []) + [{"role": "user", "content": req.prompt}]
        body: dict = {"model": req.model, "messages": msgs}
        if req.schema_:
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": "result", "schema": req.schema_}}
        try:
            d = self._call("/chat/completions", body, min(req.timeout_s, self.spec.timeout_s))
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[-300:]
            if e.code == 429:
                wait = int(e.headers.get("Retry-After") or self.cfg.runtime.rate_limit_wait_minutes * 60)
                raise RateLimited(datetime.now(timezone.utc) + timedelta(seconds=wait), detail[-200:]) from e
            return RunResult(ok=False, error="auth_missing" if e.code in (401, 403) else "crashed", error_detail=f"HTTP {e.code}: {detail}")
        except TimeoutError:
            return RunResult(ok=False, error="timeout", error_detail=f"after {req.timeout_s}s")
        except (urllib.error.URLError, json.JSONDecodeError, OSError) as e:
            return RunResult(ok=False, error="crashed", error_detail=str(e)[-300:])
        text = ((d.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        u = d.get("usage") or {}
        res = RunResult(ok=True, text=text, turns=1, usage={"input_tokens": u.get("prompt_tokens"), "output_tokens": u.get("completion_tokens")})
        if req.schema_:
            try:
                res.data = json.loads(text)
            except json.JSONDecodeError:
                res.ok, res.error, res.error_detail = False, "schema_invalid", text[-300:]
        return res

    def check(self) -> AuthStatus:
        cred = "api_key" if os.environ.get(self.spec.api_key_env or "") else "none"
        try:
            self._call("/models", None, 15)
        except Exception as e:  # noqa: BLE001
            return AuthStatus(ok=False, credential=cred, detail=f"{self.base}/models: {e}")
        return AuthStatus(ok=True, credential=cred, detail=self.base)
