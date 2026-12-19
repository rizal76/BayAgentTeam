"""Tracer that sends spans to Langfuse over OTLP/HTTP JSON (/api/public/otel/v1/traces). No SDK, no extra dependency.

Env: LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY, LANGFUSE_BASE_URL (default https://cloud.langfuse.com), optional
LANGFUSE_PROJECT_ID (then Bearer auth as Langfuse v4 documents; otherwise Basic pk:sk). The local JSONL trace is still
written, so a Langfuse outage loses nothing. Export errors are logged and never fail a run (ADR 0011, 0016).
"""
from __future__ import annotations

import base64
import contextvars
import hashlib
import json
import logging
import os
import secrets
import threading
import time
import urllib.request
from contextlib import contextmanager

from ..core.errors import ConfigError
from .tracing import JsonlTracer

log = logging.getLogger("bayagentteam.langfuse")
_current: contextvars.ContextVar[tuple[str, str] | None] = contextvars.ContextVar("bat_span", default=None)  # (trace, span)
FLUSH_AT = 50


def _attr(k: str, v) -> dict:
    if isinstance(v, bool):
        val = {"boolValue": v}
    elif isinstance(v, int):
        val = {"intValue": str(v)}
    elif isinstance(v, float):
        val = {"doubleValue": v}
    else:
        val = {"stringValue": v if isinstance(v, str) else json.dumps(v, default=str)}
    return {"key": k, "value": val}


class LangfuseTracer(JsonlTracer):
    def __init__(self, cfg):
        super().__init__(cfg)
        env = os.environ
        self.pk, self.sk = env.get("LANGFUSE_PUBLIC_KEY", ""), env.get("LANGFUSE_SECRET_KEY", "")
        if not (self.pk and self.sk):
            raise ConfigError("tracer 'langfuse' needs LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY in the environment")
        base = (env.get("LANGFUSE_BASE_URL") or env.get("LANGFUSE_HOST") or "https://cloud.langfuse.com").rstrip("/")
        self.url = f"{base}/api/public/otel/v1/traces"
        self.project = cfg.name
        self.headers = {"Content-Type": "application/json", "x-langfuse-ingestion-version": "4"}
        if env.get("LANGFUSE_PROJECT_ID"):
            self.headers |= {"Authorization": f"Bearer {self.sk}", "langfuse-project-id": env["LANGFUSE_PROJECT_ID"]}
        else:
            self.headers["Authorization"] = "Basic " + base64.b64encode(f"{self.pk}:{self.sk}".encode()).decode()
        self.buf: list[dict] = []
        self.lock = threading.Lock()

    @staticmethod
    def _trace_id(attrs: dict) -> str:
        if attrs.get("run") is not None:  # every span of one run belongs to one trace
            return hashlib.sha256(f"{attrs.get('project')}:{attrs['run']}".encode()).hexdigest()[:32]
        return secrets.token_hex(16)

    @contextmanager
    def span(self, name: str, **attrs):
        parent = _current.get()
        trace = parent[0] if parent else self._trace_id(attrs)
        span_id = secrets.token_hex(8)
        tok = _current.set((trace, span_id))
        start = time.time_ns()
        try:
            with super().span(name, **attrs) as rec:
                yield rec
        finally:
            _current.reset(tok)
            self._add(name, trace, span_id, parent[1] if parent else None, start, time.time_ns(), rec)

    def _add(self, name, trace, span_id, parent_id, start, end, rec: dict):
        a = {"langfuse.trace.name": f"{self.project} run {rec.get('run')}" if rec.get("run") is not None else name,
             "langfuse.session.id": f"{rec.get('project', self.project)}:{rec['run']}" if rec.get("run") is not None else None,
             "langfuse.observation.metadata.role": rec.get("role"), "langfuse.observation.metadata.turns": rec.get("turns"),
             "langfuse.observation.metadata.paused": "true" if rec.get("paused") else None,
             "langfuse.observation.level": "ERROR" if rec.get("error") or rec.get("ok") is False else "DEFAULT",
             "langfuse.observation.status_message": rec.get("error")}
        if rec.get("model"):  # a Claude call, not a graph node
            a["langfuse.observation.type"] = "generation"
            a["gen_ai.request.model"] = rec["model"]
            u = {k: rec["usage"][src] for k, src in (("input", "input_tokens"), ("output", "output_tokens")) if src in (rec.get("usage") or {})}
            if u:
                a["langfuse.observation.usage_details"] = json.dumps(u)
            if rec.get("cost") is not None:
                a["langfuse.observation.cost_details"] = json.dumps({"total": rec["cost"]})
        sp = {"traceId": trace, "spanId": span_id, "name": name, "kind": 1, "startTimeUnixNano": str(start), "endTimeUnixNano": str(end),
              "attributes": [_attr(k, v) for k, v in a.items() if v is not None],
              "status": {"code": 2, "message": str(rec["error"])[:200]} if rec.get("error") else {"code": 1}}
        if parent_id:
            sp["parentSpanId"] = parent_id
        with self.lock:
            self.buf.append(sp)
            full = len(self.buf) >= FLUSH_AT
        if full:
            self.flush()

    def flush(self) -> None:
        with self.lock:
            spans, self.buf = self.buf, []
        if not spans:
            return
        body = {"resourceSpans": [{"resource": {"attributes": [_attr("service.name", "bayagentteam")]},
                                   "scopeSpans": [{"scope": {"name": "bayagentteam"}, "spans": spans}]}]}
        try:
            req = urllib.request.Request(self.url, json.dumps(body).encode(), self.headers, method="POST")
            urllib.request.urlopen(req, timeout=10).read()
        except Exception as e:  # noqa: BLE001 - tracing must never fail a run
            log.warning("langfuse export failed (%d spans dropped): %s", len(spans), e)
