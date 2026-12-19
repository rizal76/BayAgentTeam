# ADR 0016: Langfuse tracing over OTLP

Status: Accepted · Date: 2026-12-14 · Supersedes [0011](0011-tracing.md)

## Decision
`adapters.tracer: langfuse` sends every span (graph node, Claude call) to Langfuse as OTLP/HTTP JSON (`POST <base>/api/public/otel/v1/traces`). Keys come from the environment: `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_BASE_URL` (default Langfuse Cloud EU), optional `LANGFUSE_PROJECT_ID`.
- One trace per run (trace id derived from project + run id); node spans parent the role calls inside them.
- A role call is a Langfuse *generation*: model, input/output tokens, cost, error level. A graph node is a plain span.
- Spans are buffered and exported on `flush()` (end of each ticket pass) or every 50 spans. An export error is logged and dropped: tracing never fails a run.
- The local JSONL file is still written, so a Langfuse outage loses nothing.

## Why not the Langfuse SDK or the legacy ingestion API
The batch `/api/public/ingestion` endpoint is deprecated in favour of OTLP; the v3+ SDK is OpenTelemetry based. Writing the small OTLP JSON payload by hand avoids pulling the OpenTelemetry stack in as a dependency. Cost: we own the payload shape.

## Consequences
- **Verified against a real server**: self-hosted Langfuse 4.97.0 from `deploy/compose.yaml` on podman. Basic `public:secret` auth is accepted (200). A real kay ticket (plan, implement, review on Claude) produced 13 observations in one trace: node spans, and three generations with real input/output tokens and cost. `pytest -m live` repeats this (`tests/live`). The Bearer + `LANGFUSE_PROJECT_ID` path follows the v4 docs but was not exercised.
- Langfuse v4 runs in `events_only` mode: the legacy `/api/public/traces` and `/observations` endpoints answer 404. Read data back with `/api/public/v2/observations?traceId=...`.
- A human gate pauses the graph with LangGraph's `GraphInterrupt`. The tracer marks that span `paused`, not `ERROR` (this showed up as a false error in the first real run).
- Prompt/response text is not sent (only metadata, tokens and cost), to keep ticket content out of the trace.
