# ADR 0010: Synchronous runtime, one run at a time

Status: Accepted · Date: 2026-12-14

## Context
Subscription limits are shared with interactive use. The plan sketched an async runtime.

## Decision
`run()` is synchronous (subprocess). One semaphore (`runtime.max_parallel`, default 1) guards model calls; at most one ticket starts per project per pass. A rate limit puts the ticket in `waiting` with a retry time and costs no attempt.

## Consequences
+ Simple and predictable on a laptop. - No parallel tickets until a worker pool exists; the lease table already allows it.
