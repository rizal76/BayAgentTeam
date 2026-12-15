"""Other models: an OpenAI-compatible runtime for chat roles, and the Claude CLI pointed at a gateway."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from bayagentteam.adapters.claude_cli import ClaudeCli
from bayagentteam.adapters.openai_compat import OpenAICompat
from bayagentteam.core.config import RuntimeSpec
from bayagentteam.core.errors import RateLimited
from bayagentteam.core.models import RunRequest
from bayagentteam.validate import validate
from tests.test_units import _pack


@pytest.fixture
def server():
    state = {"status": 200, "reply": "hello", "seen": []}

    class H(BaseHTTPRequestHandler):
        def _send(self, code, obj, headers=()):
            self.send_response(code)
            for k, v in headers:
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(json.dumps(obj).encode())

        def do_GET(self):
            self._send(state["status"], {"data": [{"id": "m"}]})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state["seen"].append((self.path, self.headers.get("Authorization"), body))
            if state["status"] == 429:
                return self._send(429, {"error": "slow down"}, [("Retry-After", "120")])
            if state["status"] != 200:
                return self._send(state["status"], {"error": "no"})
            self._send(200, {"choices": [{"message": {"content": state["reply"]}}], "usage": {"prompt_tokens": 11, "completion_tokens": 4}})

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    state["url"] = f"http://127.0.0.1:{srv.server_port}/v1"
    yield state
    srv.shutdown()


def rt(world, server, key_env="LOCAL_KEY"):
    return OpenAICompat(world.cfg, RuntimeSpec(base_url=server["url"], api_key_env=key_env))


def req(**kw):
    return RunRequest(**{"role": "coach", "prompt": "hi", "system": "be brief", "cwd": ".", "model": "qwen", **kw})


def test_chat_reply_sends_system_prompt_key_and_reports_usage(world, server, monkeypatch):
    monkeypatch.setenv("LOCAL_KEY", "sekret")
    r = rt(world, server).run(req())
    path, auth, body = server["seen"][0]
    assert r.ok and r.text == "hello" and r.usage == {"input_tokens": 11, "output_tokens": 4}
    assert path == "/v1/chat/completions" and auth == "Bearer sekret" and body["model"] == "qwen"
    assert [m["role"] for m in body["messages"]] == ["system", "user"]


def test_schema_request_returns_parsed_data_or_schema_invalid(world, server):
    server["reply"] = '{"ops": []}'
    r = rt(world, server).run(req(schema={"type": "object"}))
    assert r.ok and r.data == {"ops": []} and server["seen"][0][2]["response_format"]["type"] == "json_schema"
    server["reply"] = "not json"
    assert rt(world, server).run(req(schema={"type": "object"})).error == "schema_invalid"


def test_errors_map_to_the_engine_codes(world, server):
    server["status"] = 429
    with pytest.raises(RateLimited):
        rt(world, server).run(req())
    server["status"] = 401
    assert rt(world, server).run(req()).error == "auth_missing"
    assert rt(world, server).run(req(tools=["Read"])).error == "tool_denied"          # no tools on this runtime
    dead = OpenAICompat(world.cfg, RuntimeSpec(base_url="http://127.0.0.1:9/v1"))
    assert dead.run(req()).error == "crashed" and not dead.check().ok


def test_check_lists_models(world, server):
    assert rt(world, server).check().ok


def test_role_runtime_is_resolved_by_name_and_dryrun_ignores_it(world, server):
    from bayagentteam.core.ports import Ports
    local = rt(world, server)
    p = Ports(task=None, code=None, workspace=None, runtime="default", notifier=None, tracer=None, runtimes={"local": local})
    assert p.runtime_for("local") is local and p.runtime_for(None) == "default"


def test_validate_rejects_workers_and_claude_aliases_on_openai_compat(tmp_path):
    cfg = _pack(tmp_path,
                {"coach": "---\nname: coach\nkind: chat\nruntime: local\nmodel: sonnet\n---\nx",
                 "w": "---\nname: w\nkind: worker\nrepo_kinds: [service]\nruntime: local\nmodel: qwen\n---\nx",
                 "z": "---\nname: z\nkind: chat\nruntime: nope\n---\nx"},
                project_extra="runtimes:\n  local: {type: openai_compat, base_url: 'http://x/v1'}\n")
    errs, _ = validate(cfg)
    assert any("coach" in e and "not 'sonnet'" in e for e in errs)
    assert any("role w" in e and "can only serve chat roles" in e for e in errs)
    assert any("role z" in e and "unknown runtime" in e for e in errs)


def test_gateway_env_is_passed_and_never_shares_the_subscription_login(world, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-key")
    monkeypatch.delenv("ANTHROPIC_BASE_URL", raising=False)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    plain = ClaudeCli(world.cfg)._env()
    assert "ANTHROPIC_API_KEY" not in plain and "CLAUDE_CONFIG_DIR" not in plain       # subscription mode stays the default
    world.cfg.runtime.env = {"ANTHROPIC_BASE_URL": "http://gw:4000", "ANTHROPIC_AUTH_TOKEN": "gw-token"}
    env = ClaudeCli(world.cfg)._env()
    assert env["ANTHROPIC_BASE_URL"] == "http://gw:4000" and env["ANTHROPIC_AUTH_TOKEN"] == "gw-token"
    assert "claude-config-gateway" in env["CLAUDE_CONFIG_DIR"]                         # the CLI prefers a stored login over a token
    spec = RuntimeSpec(type="claude_cli", env={"CLAUDE_CODE_USE_BEDROCK": "1"})
    named = ClaudeCli(world.cfg, spec=spec)._env()
    assert named["CLAUDE_CODE_USE_BEDROCK"] == "1" and "ANTHROPIC_BASE_URL" not in named


def test_agents_never_inherit_the_runners_database_or_langfuse_secrets(world, monkeypatch):
    monkeypatch.setenv("BAT_DATABASE_URL", "postgresql://bat:pw@h/db")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-x")
    monkeypatch.setenv("NODE_AUTH_TOKEN", "gho_x")
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-x")
    env = ClaudeCli(world.cfg)._env()
    assert "BAT_DATABASE_URL" not in env and "LANGFUSE_SECRET_KEY" not in env and "NODE_AUTH_TOKEN" not in env
