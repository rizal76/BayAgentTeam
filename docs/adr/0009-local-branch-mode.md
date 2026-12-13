# ADR 0009: Local-branch mode for repos without a remote

Status: Accepted · Date: 2026-12-14

## Context
Many repos are local only. Pushing someone's private code to a new remote is a decision the framework must not make.

## Decision
A repo with `github: null` gets worktrees and branches as usual, but `push` is a no-op and `open_pr` returns `local:<repo>:<branch>`. The ticket comment names the branch; the owner decides with ticket-level commands and merges locally. `validate` warns for each such repo.

## Consequences
+ The whole flow works today on local repos without publishing them.
- Per-PR decisions do not exist for local repos; the ticket-level command covers them.
