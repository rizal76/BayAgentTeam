# ADR 0019: Chat roles may read the web

Status: Accepted · Date: 2026-12-16

## Context
Chat roles (planner, reviewer, coach) ran with no tools at all (`--tools ""`). Research-style roles, such as a role that gathers
sources for a document or a post, need to search and open web pages but must still never edit files, run commands or touch a repo.
Making them `worker` roles would hand them a worktree and edit tools they must not have.

## Decision
A chat role may list `tools: [WebSearch, WebFetch]`. `Context.run_role` passes a chat role only the tools in `CHAT_TOOLS`
(`WebSearch`, `WebFetch`) and drops anything else, and `validate` fails a chat role that lists any other tool. Worker roles are unchanged.
Chat roles still run in the empty scratch folder.

## Consequences
- Web pages are untrusted input: the role prompt must treat them as data (the shared prompt footer already says so), and anything
  a role reports from the web should be checked outside the model where it matters (a pack node can re-fetch cited URLs).
- Web calls cost turns: give such a role a `max_turns` that fits its job.
- Verified on the Claude Code CLI in hermetic mode on a subscription (2026-12-15).

Also in this change: an owner `/changes` on a `plan` or `chat` gate now advances `cycle`, as it already did for code steps. Before,
the revised chat answer reused the first answer's comment key and was never posted.

And: the Claude CLI's "You've hit your 5-hour limit" (and weekly) message is now read as a rate limit, so the ticket waits and resumes
by itself instead of blocking. Found by the first live content run (2026-12-16).
