import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from bayagentteam.adapters.langfuse import LangfuseTracer
from bayagentteam.core.errors import ConfigError
from bayagentteam.core.config import load_pack
from tests.test_units import _pack


@pytest.fixture
def receiver():
    got = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            got.append((self.path, dict(self.headers), json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            self.send_response(200); self.end_headers(); self.wfile.write(b"{}")

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}", got
    srv.shutdown()


def attrs(span):
    return {a["key"]: next(iter(a["value"].values())) for a in span["attributes"]}


def test_nested_spans_form_one_trace_with_a_generation(tmp_path, receiver, monkeypatch):
    url, got = receiver
    for k, v in {"LANGFUSE_PUBLIC_KEY": "pk-lf-1", "LANGFUSE_SECRET_KEY": "sk-lf-1", "LANGFUSE_BASE_URL": url}.items():
        monkeypatch.setenv(k, v)
    cfg = _pack(tmp_path)
    cfg.settings.work_root = str(tmp_path / "work")
    t = LangfuseTracer(cfg)
    with t.span("node:implement", project="demo", run=7):
        with t.span("implement", role="backend", model="sonnet", project="demo", run=7) as sp:
            sp.update(ok=True, turns=3, cost=0.12, usage={"input_tokens": 100, "output_tokens": 20})
        with pytest.raises(RuntimeError):
            with t.span("verify", project="demo", run=7):
                raise RuntimeError("tests failed")
    t.flush()
    (path, headers, body), = got
    assert path == "/api/public/otel/v1/traces" and headers["Authorization"].startswith("Basic ")
    spans = {s["name"]: s for s in body["resourceSpans"][0]["scopeSpans"][0]["spans"]}
    assert len({s["traceId"] for s in spans.values()}) == 1                      # one trace per run
    assert spans["implement"]["parentSpanId"] == spans["node:implement"]["spanId"] == spans["verify"]["parentSpanId"]
    g = attrs(spans["implement"])
    assert g["langfuse.observation.type"] == "generation" and g["gen_ai.request.model"] == "sonnet"
    assert json.loads(g["langfuse.observation.usage_details"]) == {"input": 100, "output": 20}
    assert json.loads(g["langfuse.observation.cost_details"]) == {"total": 0.12}
    assert spans["verify"]["status"]["code"] == 2 and attrs(spans["verify"])["langfuse.observation.level"] == "ERROR"
    assert (t.file).read_text().count("\n") == 3                                  # the JSONL copy is still written


def test_outage_never_fails_a_run_and_missing_keys_are_a_config_error(tmp_path, monkeypatch):
    for k in ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"):
        monkeypatch.delenv(k, raising=False)
    cfg = _pack(tmp_path)
    cfg.settings.work_root = str(tmp_path / "work")
    with pytest.raises(ConfigError):
        LangfuseTracer(cfg)
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "p"); monkeypatch.setenv("LANGFUSE_SECRET_KEY", "s")
    monkeypatch.setenv("LANGFUSE_BASE_URL", "http://127.0.0.1:9")                # nothing listens there
    t = LangfuseTracer(cfg)
    with t.span("x", run=1):
        pass
    t.flush()  # logs a warning, does not raise


def test_a_human_gate_pause_is_not_an_error(tmp_path):
    from langgraph.errors import GraphInterrupt

    from bayagentteam.adapters.tracing import JsonlTracer

    cfg = _pack(tmp_path)
    cfg.settings.work_root = str(tmp_path / "work")
    t = JsonlTracer(cfg)
    with pytest.raises(GraphInterrupt):
        with t.span("node:gate", run=1):
            raise GraphInterrupt()
    rec = json.loads(t.file.read_text().splitlines()[-1])
    assert rec["paused"] is True and "error" not in rec
