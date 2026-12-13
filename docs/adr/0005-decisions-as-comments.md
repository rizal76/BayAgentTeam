# ADR 0005: Owner decisions are slash commands in comments

Status: Accepted · Date: 2026-12-14

## Context
A GitHub account cannot approve its own PR, and the owner and the runner often share one account.

## Decision
`/approve`, `/changes <text>`, `/reject` at the start of a line in a comment on the ticket (whole ticket) or on a PR (that PR). Only `owner.github_logins` count; comments older than the gate are ignored; comments containing the runner's hidden marker `<!-- bat: -->` are never commands, so help text that mentions commands cannot approve anything. A merged PR is an approval; a PR closed unmerged is a rejection. Tickets from other authors are ignored.

## Consequences
+ Works with a single account and needs no webhook. The gate resumes on the next poll pass.
- Polling spends GitHub API calls; webhooks are a later deployment mode.
