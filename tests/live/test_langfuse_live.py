"""Against a real Langfuse (e.g. deploy/compose.yaml). Skipped unless these are set:

  LANGFUSE_BASE_URL=http://127.0.0.1:3000  LANGFUSE_PUBLIC_KEY=pk-lf-...  LANGFUSE_SECRET_KEY=sk-lf-...  pytest -m live
"""
import base64
import hashlib
import json
import os
import random
import time
import urllib.request

import pytest

from bayagentteam.adapters.langfuse import LangfuseTracer
from tests.test_units import _pack

pytestmark = pytest.mark.live
KEYS = ("LANGFUSE_BASE_URL", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY")


def get(path):
    auth = base64.b64encode(f"{os.environ['LANGFUSE_PUBLIC_KEY']}:{os.environ['LANGFUSE_SECRET_KEY']}".encode()).decode()
    req = urllib.request.Request(os.environ["LANGFUSE_BASE_URL"].rstrip("/") + path, headers={"Authorization": "Basic " + auth})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())


def test_spans_arrive_as_one_trace_with_a_generation(tmp_path):
    if not all(os.environ.get(k) for k in KEYS):
        pytest.skip("set " + ", ".join(KEYS))
    cfg = _pack(tmp_path)
    cfg.settings.work_root = str(tmp_path / "work")
    run = random.randint(10**6, 10**9)
    t = LangfuseTracer(cfg)
    with t.span("node:implement", project="p", run=run):
        with t.span("implement", role="backend", model="sonnet", project="p", run=run) as sp:
            sp.update(ok=True, turns=3, cost=0.12, usage={"input_tokens": 100, "output_tokens": 20})
        with pytest.raises(RuntimeError):
            with t.span("verify", project="p", run=run):
                raise RuntimeError("tests failed")
    t.flush()
    trace_id = hashlib.sha256(f"p:{run}".encode()).hexdigest()[:32]
    deadline, rows = time.time() + 90, []
    while time.time() < deadline:  # ingestion is asynchronous (queue, worker, ClickHouse)
        try:  # Langfuse v4 serves observations; the legacy /traces endpoints answer 404 in events_only mode
            rows = get(f"/api/public/v2/observations?traceId={trace_id}&fields=core,basic,model,usage&limit=10")["data"]
        except Exception:  # noqa: BLE001
            rows = []
        if len(rows) >= 3:
            break
        time.sleep(3)
    assert len(rows) == 3, rows
    obs = {o["name"]: o for o in rows}
    gen = obs["implement"]
    assert gen["type"] == "GENERATION" and gen["model"] == "sonnet" and gen["parentObservationId"] == obs["node:implement"]["id"]
    assert gen["usageDetails"]["input"] == 100 and gen["usageDetails"]["output"] == 20 and abs(gen["totalCost"] - 0.12) < 1e-9
    assert obs["node:implement"]["isRootObservation"] and obs["node:implement"]["sessionId"] == f"p:{run}"
    assert obs["verify"]["level"] == "ERROR" and obs["verify"]["statusMessage"]
