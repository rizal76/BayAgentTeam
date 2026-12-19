# ADR 0011: Local JSONL tracing first, Langfuse later

Status: **Superseded by [ADR 0016](0016-langfuse-tracing.md)** (Langfuse added; the JSONL file is still written) · Date: 2026-12-14

## Context
Observability is required, but Langfuse needs a service and a key.

## Decision
The `Tracer` port opens a span around every graph node and every Claude run (role, turns, cost estimate, error, seconds) and appends it to `<work_root>/<project>/traces.jsonl`. Usage is also stored per run in SQLite. Every state change is visible as a label or comment on the ticket.

## Consequences
+ Cost and failures per role are queryable with plain tools. - A Langfuse adapter is a later plugin behind the same port.
