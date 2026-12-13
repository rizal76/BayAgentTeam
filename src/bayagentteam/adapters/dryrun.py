"""A runtime that calls no model. `bayagentteam once --dry-run` uses it to smoke-test the whole wiring
(board, worktrees, PRs, gate) without spending subscription usage."""
from __future__ import annotations

from pathlib import Path

from ..core.models import AuthStatus, RunRequest, RunResult


class DryRunRuntime:
    def __init__(self, cfg=None):
        pass

    def check(self) -> AuthStatus:
        return AuthStatus(ok=True, credential="dry-run", detail="no model is called")

    def run(self, req: RunRequest) -> RunResult:
        props = (req.schema_ or {}).get("properties", {})
        if "steps" in props:  # plan
            h = req.meta["plan_hint"]
            plan = {"summary": "dry-run plan", "steps": [{"id": "s1", "repo": h["repo"], "role": h["role"],
                                                          "goal": req.meta.get("title", "dry run"), "acceptance": ["file written"]}]}
            return RunResult(ok=True, data=plan, text="plan", turns=1, cost_estimate=0.0)
        if "ops" in props:  # curator
            return RunResult(ok=True, data={"ops": []}, text="{}", turns=1, cost_estimate=0.0)
        if req.tools:  # worker: leave a visible change
            (Path(req.cwd) / "DRYRUN.md").write_text(f"dry run by role {req.role}\n")
            return RunResult(ok=True, text="wrote DRYRUN.md", turns=1, cost_estimate=0.0)
        return RunResult(ok=True, text=f"dry-run reply from {req.role}", turns=1, cost_estimate=0.0)
