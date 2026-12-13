# ADR 0014: Skills are loaded per role

Status: Accepted · Date: 2026-12-14

## Context
ADR 0002 runs every Claude call hermetically (`--disable-slash-commands`, no user settings), so no role sees the owner's skills. That keeps calls cheap, but some roles need a skill to do their job well, e.g. a UI/UX designer needs a design skill to avoid generic output, a tester needs a TDD skill.

## Decision
A role lists `skills: [name, ...]` (`+skills` appends when it `extends` another role). A skill is a folder with `SKILL.md`, found in this order: `<pack>/skills/`, `~/.bayagentteam/library/skills/`, `~/.claude/skills/` (the owner's own).
The runner reads `SKILL.md` (front matter dropped, capped at 24k chars), puts it in that role's system prompt under `## Skill: <name>`, and adds the skill folder with `--add-dir` so a worker can `Read` its `references/` on demand. Other roles get nothing.
`validate` fails on an unknown skill.

## Why not the CLI's own skill loading
It would need `--disable-slash-commands` off, which also exposes every other skill and costs the 166k-token prompt back. It would also make the role's behaviour depend on the machine's global setup.

## Consequences
- Cost scales with the skills listed: ~3-5k tokens per skill on every call of that role. Keep the list short.
- Skill scripts need the `Bash` tool, which a role may deny (the built-in `uiux` does). Then only the text and `references/` are used.
- A pack that must be portable should copy the skill into `<pack>/skills/` instead of relying on `~/.claude/skills`.
