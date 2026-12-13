# ADR 0013: v0.1 scope and known gaps

Status: Accepted · Date: 2026-12-14

## Built
Engine, SDLC and chat workflows, multi-repo plans with dependency order and per-PR decisions, owner gates, memory, knowledge (markdown, HTTP RAG), GitHub adapters, Claude CLI runtime, dry-run runtime, CLI, validation, 34 offline tests, a live e2e against private GitHub repos.

## Not built (deliberately)
Postgres and multi-machine leases (0003) · Langfuse (0011) · webhooks and event-driven mode · Claude Agent SDK adapter · local embedding model (0007) · MCP servers granted per role (skills per role: ADR 0014) · per-repo leases / worker pool · project-level cross-repo `checks:` stage · daily usage cap (only per-ticket) · `memory promote` · extraction on plain owner comments or ticket done (only `/changes`) · claude.ai usage-window awareness beyond reacting to a rate-limit error.

## Known risks
- The Claude CLI error texts used to classify rate limit and auth failures are matched by regex and were exercised with a fake binary, not a real limit.
- Workers' deny-lists are advisory; protect base branches.
- A worktree has no `node_modules` or virtualenv: a repo's `setup_cmd` must create them.
