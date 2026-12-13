# ADR 0004: Ports and adapters; the runner pushes, workers cannot

Status: Accepted · Date: 2026-12-14

## Context
Agents can be wrong and inputs hostile. Every guard must sit outside the model.

## Decision
The core imports Protocols only (`TaskBackend`, `CodeHost`, `Workspace`, `ClaudeRuntime`, `Notifier`, `Tracer`). Adapters translate to one external API, return core models, and make every write idempotent by key. Workers run in a per-ticket git worktree and cannot `git push` (deny-list); the runner pushes. After a step the runner compares a `fingerprint()` (HEAD + status) of the other worktrees; a changed one fails the step.

## Consequences
+ Swapping GitHub for another host is an adapter. Fakes in `bayagentteam.testing.fakes` make graph tests offline.
- A deny-list is advisory against a determined model: branch protection on the base branch is the real wall and the README says so.
