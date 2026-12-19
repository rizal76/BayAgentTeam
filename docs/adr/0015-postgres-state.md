# ADR 0015: Postgres is the production state store

Status: Accepted · Date: 2026-12-14 · Supersedes [0003](0003-sqlite-state.md)

## Context
ADR 0003 started on SQLite because v0.1 was one owner on one machine. The target is now larger: several runners, several projects, a shared database that survives a machine.

## Decision
`Store` runs on Postgres or SQLite behind one class; the SQL is written once with `?` placeholders. The target is chosen by `BAT_DATABASE_URL` (environment wins), then `settings.database_url`, then `settings.db_path` (a SQLite file).
- LangGraph checkpoints go to the same database (`langgraph-checkpoint-postgres`), so a ticket resumes on any machine.
- **Leases use the database clock** (`clock_timestamp()` / SQLite `julianday`), so runners with skewed clocks cannot both hold a lease. A heartbeat thread renews it.
- Schema creation takes a Postgres advisory lock, so two runners starting together do not race on `create table`.
- A dropped connection is reopened once and the statement retried.
- Run ids are `bigserial`; money-like columns are `double precision`.
- SQLite remains the zero-setup default (`init`, the hello pack, tests) and is the same code path.

## Moving an existing SQLite install
`bayagentteam migrate-state [--from file.db] [--to postgresql://...]` copies runs, usage log and memory notes. The source is opened read-only (keep it as the rollback copy), rows already in the target are left alone so it is safe to repeat, and the id sequences are moved past the copied ids. Leases (transient) and graph checkpoints (finished runs are not resumed) are not copied. Rollback is unsetting `BAT_DATABASE_URL`.

## Consequences
+ Multi-machine runners, one source of truth, ordinary backups.
+ The whole test suite runs on both backends: set `BAT_TEST_DATABASE_URL` and each test gets its own schema. Verified on Postgres 17 in a podman container and in CI.
- Another service to run. Migrations are `create table if not exists`: there is no schema-evolution tool yet, so a column change needs a manual migration until one is added.
- A statement is retried after a reconnect; the writes are idempotent by design (ADR 0005), but a retried `insert into runs` could create a second run row if the first commit landed before the connection died.
