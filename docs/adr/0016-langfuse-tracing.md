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
- **Not tested against a live Langfuse** (no Docker in the author's environment): the payload is checked against a fake receiver in `tests/test_langfuse.py`. Auth is Basic `public:secret` unless `LANGFUSE_PROJECT_ID` is set, then Bearer as Langfuse v4 documents. Try it with `bayagentteam doctor` and one ticket before relying on it.
- Prompt/response text is not sent (only metadata, tokens and cost), to keep ticket content out of the trace.
