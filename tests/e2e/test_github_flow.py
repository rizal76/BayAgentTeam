"""Real GitHub, no model: the whole ticket flow against a PRIVATE board repo and a PRIVATE sandbox repo.

  BAT_E2E_BOARD=you/board  BAT_E2E_REPO=you/sandbox  BAT_E2E_REPO_PATH=/path/to/clone-of-sandbox \
  BAT_E2E_OWNER=you  pytest -m e2e

The sandbox needs a test command that passes on a fresh checkout (the dry-run worker adds DRYRUN.md).
Everything the test creates (issues, PRs, branches) is closed or deleted afterwards.
"""
import json
import os
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
import yaml

from bayagentteam.core.config import load_pack
from bayagentteam.engine.context import build_context
from bayagentteam.engine.runner import poll_once
from bayagentteam.engine.store import Store
from tests.conftest import fresh_db_target

pytestmark = pytest.mark.e2e
ENV = {k: os.environ.get(k) for k in ("BAT_E2E_BOARD", "BAT_E2E_REPO", "BAT_E2E_REPO_PATH", "BAT_E2E_OWNER")}


@pytest.fixture
def langfuse(monkeypatch):
    """A local Langfuse stand-in: the real flow must deliver its spans here."""
    spans = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            spans.extend(body["resourceSpans"][0]["scopeSpans"][0]["spans"])
            self.send_response(200); self.end_headers(); self.wfile.write(b"{}")

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    for k, v in {"LANGFUSE_PUBLIC_KEY": "pk", "LANGFUSE_SECRET_KEY": "sk", "LANGFUSE_BASE_URL": f"http://127.0.0.1:{srv.server_port}"}.items():
        monkeypatch.setenv(k, v)
    yield spans
    srv.shutdown()


def gh(*a):
    return subprocess.run(["gh", *a], capture_output=True, text=True, check=True).stdout


@pytest.fixture
def ctx(tmp_path, langfuse):
    if not all(ENV.values()):
        pytest.skip("set BAT_E2E_BOARD, BAT_E2E_REPO, BAT_E2E_REPO_PATH, BAT_E2E_OWNER")
    (tmp_path / "project.yaml").write_text(yaml.safe_dump({
        "name": "e2e", "adapters": {"tracer": "langfuse"}, "owner": {"github_logins": [ENV["BAT_E2E_OWNER"]]}, "board": {"mode": "central", "repo": ENV["BAT_E2E_BOARD"]},
        "settings": {"work_root": str(tmp_path / "work"), "db_path": str(tmp_path / "state.db")},
        "repos": {"sandbox": {"github": ENV["BAT_E2E_REPO"], "kind": "service", "path": ENV["BAT_E2E_REPO_PATH"], "base": "main",
                              "test_cmd": 'python3 -m unittest discover -s . -p "test_*.py"'}},
        "repo_order": ["sandbox"]}))
    c = build_context(load_pack(tmp_path), store=Store(fresh_db_target(str(tmp_path / "state.db"))), runtime="dry-run")
    c.ports.task.ensure_setup(ENV["BAT_E2E_BOARD"])
    return c


def labels(n):
    return {l["name"] for l in __import__("json").loads(gh("issue", "view", str(n), "-R", ENV["BAT_E2E_BOARD"], "--json", "labels"))["labels"]}


def test_create_plan_pr_changes_approve_done(ctx, langfuse):
    t = ctx.ports.task.create("e2e", ENV["BAT_E2E_BOARD"], "e2e: bat flow", "dry-run ticket", ["agent:ready", "repo:sandbox"])
    branch = f"agent/{t.number}-e2e-bat-flow"
    try:
        assert poll_once([ctx])["started"] == 1
        assert "agent:review" in labels(t.number)
        pr = gh("pr", "list", "-R", ENV["BAT_E2E_REPO"], "--head", branch, "--json", "number", "--jq", ".[0].number").strip()
        assert pr, "a PR was opened on the sandbox"
        assert poll_once([ctx])["resumed"] == 0          # nobody decided yet
        time.sleep(2)
        gh("pr", "comment", pr, "-R", ENV["BAT_E2E_REPO"], "--body", "/changes add a docstring")
        time.sleep(2)
        assert poll_once([ctx])["resumed"] == 1 and "agent:review" in labels(t.number)   # reworked, back at the gate
        time.sleep(2)
        gh("issue", "comment", str(t.number), "-R", ENV["BAT_E2E_BOARD"], "--body", "/approve")
        time.sleep(2)
        assert poll_once([ctx])["resumed"] == 1
        assert "agent:done" in labels(t.number)
        # idempotency: re-running a pass creates no second PR or comment
        n = len(gh("api", f"repos/{ENV['BAT_E2E_BOARD']}/issues/{t.number}/comments", "--paginate", "--jq", ".[].id").split())
        poll_once([ctx])
        assert len(gh("api", f"repos/{ENV['BAT_E2E_BOARD']}/issues/{t.number}/comments", "--paginate", "--jq", ".[].id").split()) == n
        # tracing: the real flow reached the (fake) Langfuse, with generations for the model calls
        names = {sp["name"] for sp in langfuse}
        assert {"node:plan", "node:implement", "node:gate"} <= names, names
        assert any(a["key"] == "langfuse.observation.type" for sp in langfuse for a in sp["attributes"])
    finally:
        subprocess.run(["gh", "pr", "close", branch, "-R", ENV["BAT_E2E_REPO"], "--delete-branch"], capture_output=True)
        subprocess.run(["gh", "issue", "close", str(t.number), "-R", ENV["BAT_E2E_BOARD"]], capture_output=True)
