"""Turn raw owner decisions into one resume value (LLD 7)."""
from __future__ import annotations

from ..core.models import Decision


def settle(ds: list[Decision], pr_repos: list[str]) -> dict[str, dict] | None:
    """Return {repo or "*": {kind, feedback}} when the gate can resume, else None (keep waiting).

    Rules: the latest decision per target wins. Any reject stops the ticket. Any changes resumes at once.
    Otherwise the ticket resumes when it is approved as a whole or every PR is approved.
    """
    latest: dict[str, Decision] = {}
    for d in sorted(ds, key=lambda d: d.at):
        latest[d.repo or "*"] = d
    rejects = [d for d in latest.values() if d.kind == "reject"]
    if rejects:
        return {"*": {"kind": "reject", "feedback": rejects[0].feedback}}
    changes = {k: {"kind": "changes", "feedback": d.feedback} for k, d in latest.items() if d.kind == "changes"}
    if changes:
        return changes
    if "*" in latest or (pr_repos and all(latest.get(r) and latest[r].kind == "approve" for r in pr_repos)):
        return {"*": {"kind": "approve", "feedback": ""}}
    return None


def outcome_of(decisions: dict[str, dict]) -> str:
    kinds = {d["kind"] for d in decisions.values()}
    return "reject" if "reject" in kinds else "changes" if "changes" in kinds else "approve"
