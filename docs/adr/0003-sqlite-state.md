# ADR 0003: SQLite for runs, leases, memory and graph checkpoints in v0.1

Status: **Superseded by [ADR 0015](0015-postgres-state.md)** (Postgres is the production store; SQLite stays for development) · Date: 2026-12-14

## Context
The plan chose Postgres. Version one is one owner on one machine; Docker is not assumed; the LangGraph SQLite saver is a first-party package.

## Decision
One SQLite file per pack (`settings.db_path`) holds `runs`, `leases`, `usage_log`, `notes` and the LangGraph checkpoint tables. Leases use an upsert that only takes an expired or own row, renewed by a heartbeat thread.

## Consequences
+ Zero setup, trivially testable, same crash-resume behaviour (a lease expires, the next pass resumes from the checkpoint).
- No concurrent runners across machines. Move to Postgres behind the same store functions when a server deployment needs it.
