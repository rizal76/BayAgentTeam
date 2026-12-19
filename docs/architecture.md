# Architecture (as built, v0.1)

```
project pack (data)  ──►  core (engine, nodes, roles, memory)  ──►  ports  ──►  adapters  ──►  GitHub · Claude CLI / other models · git · Postgres · Langfuse
```

| Module | Responsibility |
| --- | --- |
| `core/` | models, ports (Protocols), pack config (pydantic), role loader with layers and `extends`, prompt assembly |
| `engine/compiler.py` | workflow YAML → LangGraph `StateGraph`; conditional edges from each node's `outcome()` |
| `engine/runner.py` | one pass: resume decided tickets, resume rate-limited ones, start at most one ready ticket per project. Leases make a pass safe to repeat |
| `engine/store.py` | Postgres or SQLite: `runs`, `leases`, `usage_log`, `notes`. The matching LangGraph saver holds graph state in the same database (0015) |
| `engine/decisions.py` | settle owner decisions into one resume value |
| `nodes/builtin.py` | plan, pick_step, implement, verify, commit_step, review, open_prs, owner_gate, finish, rejected, block, chat_reply, write_doc |
| `adapters/` | `github` (issues + `gh` PRs), `git_workspace` (worktrees), `claude_cli`, `openai_compat`, `dryrun`, `tracing` (JSONL), `langfuse` (OTLP) |
| `memory/`, `knowledge/` | scoped notes + curator; markdown and HTTP RAG sources |
| `validate.py` | graph reachability, outcome coverage, roles, adapters, repos, gate-before-merge rule, secrets |

## Ticket lifecycle

`ready → working → review (gate) → working → … → done | blocked`, `waiting` when the Claude usage limit is hit (resumes by itself at the retry time, no attempt used).

- One ticket is one LangGraph thread: `<project>:<board>#<n>@<start-ms>`. The `runs` table maps a ticket to its latest thread.
- `owner_gate` calls `interrupt()` as its first line, so no side effect can repeat on resume. PRs are opened *before* the gate by `open_prs`.
- Decisions: ticket comment `/approve` approves every PR; a PR comment decides that PR; `/changes` reworks that repo's step and every step that depends on it; any `/reject` blocks the ticket; a merged PR counts as approval, a closed unmerged PR as rejection. The gate resumes when any PR has `changes`/`reject`, or when all are approved.
- Steps follow `depends_on` (default: `repo_order`). A later step sees earlier steps' summaries and `contract` files, and their worktrees read-only via `--add-dir`.

## Differences from the original HLD/LLD

Each is an ADR: Claude CLI instead of the Agent SDK (0002), synchronous runtime (0010), no embeddings (0007), memory in plain SQLite instead of LangGraph Store (0007), `fingerprint()` instead of `untouched()` on the workspace port (0004), local-branch mode (0009).

Further: v0.2 changes are ADRs 0014 (skills), 0015 (Postgres), 0016 (Langfuse), 0017 (other models), 0018 (reference deployment). Diagram sources are in `docs/diagrams/` (Archify JSON; see the README).
