# ADR 0006: One pack per project; library roles are templates, not shared agents

Status: Accepted · Date: 2026-12-14

## Context
Owner answer to the plan's open questions: agents such as backend or frontend must be specific per project because their character differs; a role such as a Coach exists only in the one project that needs it.

## Decision
Roles are resolved pack > `~/.bayagentteam/library` > built-in. A pack role may `extends` the same-named library role (front matter merged, `+key` appends to lists, bodies concatenated) or stand alone. Memory, database rows, work folders and tokens are all namespaced by project; only `owner`-scope notes are shared.

## Consequences
+ A project gets the generic role as a starting point and makes it its own. Project-only agents (a Coach, a Teacher) simply live in that pack.
- Library roles are deliberately thin; the value is in each pack's role text and seeded memory.
