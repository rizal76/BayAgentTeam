"""Notes in the Store, written only by validated curator operations (ADR 0007)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ValidationError

from ..core.models import Note, RunRequest

CAP_CHARS = {"owner": 2000, "role": 6000, "project": 4000}


class NoteOp(BaseModel):
    op: Literal["add", "update", "delete"]
    scope: Literal["owner", "role", "project"]
    id: str | None = None
    text: str = ""
    role: str | None = None


class NoteOps(BaseModel):
    ops: list[NoteOp] = []


CURATOR_SYSTEM = (
    "You are the memory curator. Read the owner's feedback and decide which LASTING preferences or facts "
    "should be remembered. Return JSON {\"ops\": [{op: add|update|delete, scope: owner|role|project, "
    "role?: <role name for role scope>, id?: <existing note id for update/delete>, text: <one short fact>}]}. "
    "Rules: keep lasting preferences and facts only. Never save secrets, credentials or task details. "
    "Update a note when the owner contradicts it; delete it when asked to forget. Return {\"ops\": []} when nothing lasts."
)


class MemoryService:
    def __init__(self, store, project: str, root: Path):
        self.store, self.project, self.root = store, project, root

    def load(self, role_name: str, scopes: list[str]) -> dict[str, list[Note]]:
        out: dict[str, list[Note]] = {}
        for sc in scopes:
            rows = self.store.notes(self.project, sc, role_name)
            kept, used = [], 0
            for r in rows:  # newest first, whole notes while they fit the cap
                if used + len(r["text"]) > CAP_CHARS[sc]:
                    break
                kept.append(Note(id=r["id"], scope=sc, text=r["text"]))
                used += len(r["text"])
            out[sc] = kept
        return out

    def apply(self, ops: NoteOps, source: str, writable: list[str], default_role: str) -> list[str]:
        """Apply curator operations. Returns human-readable lines for the ticket comment."""
        lines = []
        for o in ops.ops:
            if o.scope not in writable:
                continue
            role = (o.role or default_role) if o.scope == "role" else None
            if o.op == "delete" and o.id:
                if self.store.note_delete(self.project, o.id):
                    lines.append(f"forgot `{o.id}`")
            elif o.text.strip() and o.op in ("add", "update"):
                nid = self.store.note_put(self.project, o.scope, role, o.text.strip(), id=o.id if o.op == "update" else None, source=source)
                lines.append(f"saved for {o.scope}{'/' + role if role else ''}: {o.text.strip()} (`{nid}`)")
        return lines

    def learn(self, ctx, ticket, feedback: str, role_name: str, source: str) -> list[str]:
        """Run the curator on owner feedback. A bad answer saves nothing."""
        if not feedback.strip():
            return []
        existing = [f"{r['id']} [{r['scope']}{'/' + r['role'] if r['role'] else ''}] {r['text']}" for r in self.store.notes_all(self.project, role_name)]
        req = RunRequest(
            role="curator", system=CURATOR_SYSTEM, cwd=ctx.scratch(), model="haiku", max_turns=3, tools=[],
            schema=NoteOps.model_json_schema(),
            prompt=f"Role that received the feedback: {role_name}\nExisting notes:\n" + ("\n".join(existing) or "(none)")
            + f"\n\nOwner feedback:\n{feedback}")
        res = ctx.ports.runtime.run(req)
        if not res.ok or not res.data:
            return []
        try:
            ops = NoteOps.model_validate(res.data)
        except ValidationError:
            return []
        return self.apply(ops, source, ["owner", "role", "project"], role_name)

    def seed(self, path: Path) -> int:
        """Import memory-seed/<role>.yaml (a list of strings or {key, text, scope}). Idempotent by stable id."""
        n = 0
        for f in sorted(path.glob("*.yaml")):
            role = f.stem
            for i, item in enumerate(yaml.safe_load(f.read_text()) or []):
                item = {"text": item} if isinstance(item, str) else item
                scope = item.get("scope", "project" if role == "project" else "role")
                nid = f"seed:{role}:{item.get('key', i)}"
                self.store.note_put(self.project, scope, None if scope != "role" else role, item["text"], id=nid, source="seed")
                n += 1
        return n


def dumps(notes: dict[str, list[Note]]) -> str:
    return json.dumps({k: [n.text for n in v] for k, v in notes.items()})
