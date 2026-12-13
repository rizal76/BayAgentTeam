"""Node contract and shared helpers. A node returns only the state keys it changes."""
from __future__ import annotations

from ..core.config import NodeSpec
from ..core.models import Ticket


class Node:
    name: str = ""
    outcomes: tuple[str, ...] = ()  # empty = a single next node

    def run(self, state: dict, ctx, spec: NodeSpec) -> dict:
        raise NotImplementedError

    def outcome(self, state: dict, ctx, spec: NodeSpec) -> str:
        raise NotImplementedError


def ticket_of(state: dict) -> Ticket:
    return Ticket(project=state["project"], board=state["board"], number=state["issue_number"], title=state.get("title", ""),
                  body=state.get("body", ""), labels=state.get("labels", []), author=state.get("author", ""), url=state.get("url", ""))


def cur(state: dict) -> dict:
    return next(s for s in state["steps"] if s["id"] == state["current"])


def with_step(state: dict, sid: str, **kw) -> list[dict]:
    return [{**s, **kw} if s["id"] == sid else s for s in state["steps"]]


def tail(text: str, n: int = 1500) -> str:
    return text if len(text) <= n else "…" + text[-n:]
