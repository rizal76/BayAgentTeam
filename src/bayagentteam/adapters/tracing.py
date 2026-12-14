"""Tracer: a JSONL file per project. Langfuse can replace it later behind the same port (ADR 0011)."""
from __future__ import annotations

import json
import time
from contextlib import contextmanager
from pathlib import Path


class JsonlTracer:
    def __init__(self, cfg):
        self.file = cfg.expand(cfg.settings.work_root) / cfg.name / "traces.jsonl"
        self.file.parent.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def span(self, name: str, **attrs):
        t0, rec = time.time(), {"span": name, **attrs}
        try:
            yield rec  # callers add fields (turns, usage) before the span closes
        except Exception as e:
            if type(e).__name__ in ("GraphInterrupt", "NodeInterrupt"):  # a human gate pausing the graph is not a failure
                rec["paused"] = True
            else:
                rec["error"] = f"{type(e).__name__}: {e}"[:300]
            raise
        finally:
            rec["seconds"] = round(time.time() - t0, 2)
            rec["at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            with self.file.open("a") as f:
                f.write(json.dumps(rec, default=str) + "\n")

    def flush(self) -> None:
        pass


class NullTracer:
    def __init__(self, cfg=None):
        pass

    @contextmanager
    def span(self, name: str, **attrs):
        yield {}

    def flush(self) -> None:
        pass
