# ADR 0002: Run Claude through the Claude Code CLI on the owner's subscription, hermetically

Status: Accepted · Date: 2026-12-14

## Context
No API key is wanted. The first spike (2026-12-14, Claude Code 2.1.x) showed: `claude -p --output-format json --json-schema …` returns `structured_output`, usage, turns and a client-side cost estimate on a subscription login. A trivial call from a normal interactive setup cost ~166k cache tokens (user hooks, plugins, skills, MCP); with `--setting-sources project --disable-slash-commands --strict-mcp-config` the same call cost ~3k tokens and still authenticated.

## Decision
`ClaudeRuntime` is one port. The first adapter shells out to `claude -p` with those hermetic flags plus `--no-session-persistence`. Chat roles get `--tools ""`; workers get `--tools`, `--allowedTools`, `--disallowedTools`, `--permission-mode acceptEdits`, `--add-dir`. `ANTHROPIC_API_KEY` is removed from the child environment and `doctor` fails when it is set. Never use `--bare` (it ignores the subscription login). Error codes: auth_missing, auth_expired, rate_limited, max_turns, schema_invalid, timeout, tool_denied, crashed. `rate_limited` raises and puts the ticket in `waiting`.

## Consequences
+ No extra dependency; works with the login already on the machine; runs are cheap and isolated from personal config.
- The cost number is an estimate, not a bill; the subscription limit is the real ceiling and it is shared with interactive use.
- Hermetic runs do not load the owner's user-level CLAUDE.md. Project rules are injected through role prompts and `conventions/`.
- The Agent SDK adapter is deferred; the port allows it later without pack changes.
