# ADR 0008: A human gate before anything leaves a branch, and after the plan for risky tickets

Status: Accepted · Date: 2026-12-14

## Context
Owner answer: risky tickets need a gate between plan and implement as well as before merge.

## Decision
`validate` fails a workflow whose `open_prs` is not followed by an `owner_gate`. A ticket labelled with any of `risky_labels` posts its plan, sets `agent:review` and the `plan_gate` pauses until `/approve`; `/changes` re-plans with the feedback. Non-risky tickets pass the plan gate deterministically (same result on resume). Agents never merge or deploy.

## Consequences
+ The cheapest place to catch a wrong plan is before code is written.
- A risky ticket needs two owner interactions.
