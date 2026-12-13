"""Knowledge sources: a markdown folder or an HTTP RAG endpoint. Search is injected into the prompt."""
from __future__ import annotations

import json
import re
import urllib.request
from pathlib import Path

from ..core.config import ProjectConfig
from ..core.models import Passage

_WORD = re.compile(r"[a-z0-9]{3,}")


class MarkdownSource:
    def __init__(self, name: str, path: Path):
        self.name, self.path = name, path

    def _chunks(self):
        files = [self.path] if self.path.is_file() else sorted(self.path.rglob("*.md"))
        for f in files:
            for block in re.split(r"\n\s*\n", f.read_text(errors="ignore")):
                if block.strip():
                    yield f, block.strip()[:1200]

    def search(self, query: str, k: int = 4) -> list[Passage]:
        q = set(_WORD.findall(query.lower()))
        scored = []
        for f, block in self._chunks():
            score = len(q & set(_WORD.findall(block.lower())))
            if score:
                scored.append((score, f, block))
        scored.sort(key=lambda x: -x[0])
        return [Passage(source=self.name, text=b, ref=str(f.name)) for _, f, b in scored[:k]]


class HttpRagSource:
    """POST {url} with {"query", <k_field>: k}; accepts a list or {"results"|"passages": [...]} of {text|content, ref|id|source}."""

    def __init__(self, name: str, url: str, k: int = 4, timeout: int = 20, k_field: str = "k"):
        self.name, self.url, self.k, self.timeout, self.k_field = name, url, k, timeout, k_field

    def search(self, query: str, k: int = 4) -> list[Passage]:
        req = urllib.request.Request(self.url, data=json.dumps({"query": query, self.k_field: k or self.k}).encode(),
                                     headers={"content-type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                data = json.load(r)
        except Exception:  # a down RAG service must not block a ticket; the role works without passages
            return []
        items = data if isinstance(data, list) else data.get("results") or data.get("passages") or []
        return [Passage(source=self.name, text=str(i.get("text") or i.get("content") or ""),
                        ref=str(i.get("ref") or i.get("id") or i.get("source") or "")) for i in items[:k] if isinstance(i, dict)]


class KnowledgeService:
    def __init__(self, cfg: ProjectConfig):
        self.sources: dict[str, object] = {}
        for name, spec in cfg.knowledge.items():
            t = spec.get("type")
            if t == "markdown":
                p = Path(spec["path"]).expanduser()
                self.sources[name] = MarkdownSource(name, p if p.is_absolute() else cfg.root / p)
            elif t == "http_rag":
                self.sources[name] = HttpRagSource(name, spec["url"], spec.get("k", 4), k_field=spec.get("k_field", "k"))

    def search(self, names: list[str], query: str, k: int = 4) -> list[Passage]:
        out: list[Passage] = []
        for n in names:
            if n in self.sources:
                out += self.sources[n].search(query, k)
        return out
