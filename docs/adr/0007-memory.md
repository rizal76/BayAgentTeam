# ADR 0007: Memory is scoped notes written by a validated curator; no embeddings yet

Status: Accepted · Date: 2026-12-14

## Context
Agents should learn the owner's preferences and project facts. LangMem needs an API key; local embeddings are wanted but unverified here.

## Decision
Notes live in SQLite with scope `owner` / `role` / `project` (role and project are namespaced by project). Stable rules stay in `conventions/*.md` under git. After a `/changes` decision a curator chat role returns add/update/delete operations as JSON; invalid output saves nothing; every applied op is posted on the ticket so it can be undone with `memory forget`. Notes load whole, newest first, under a per-scope size cap. `memory seed` imports `memory-seed/<role>.yaml` with stable ids (idempotent).

## Consequences
+ Everything is inspectable and undoable. No key, no vector store.
- Search by meaning is deferred (owner wants a local embedding model: add it when notes outgrow the cap).
