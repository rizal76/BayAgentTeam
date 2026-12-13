# ADR 0001: Packs are data, one engine serves many projects

Status: Accepted · Date: 2026-12-14

## Context
The framework must serve several unrelated projects (different repos, agents and ways of working) without code changes, and must never mention any one product.

## Decision
A project is a *pack* folder: `project.yaml`, `workflows/*.yaml`, `roles/*.md`, `conventions/`, `memory-seed/`. Workflows compile to a LangGraph graph. Roles are markdown with YAML front matter. Anything a project needs beyond data ships as a plugin (entry points `bayagentteam.adapters` / `bayagentteam.nodes`).

## Consequences
+ Adding a project is adding a folder. `validate` can check a pack without running it.
+ The public framework repo stays free of product knowledge; packs can be private.
- Config can grow before a second project proves it. Fields are added only when a real project needs them.
