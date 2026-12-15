# BayAgentTeam

[![ci](https://github.com/rizal76/BayAgentTeam/actions/workflows/ci.yml/badge.svg)](https://github.com/rizal76/BayAgentTeam/actions/workflows/ci.yml)
[![license: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
![python](https://img.shields.io/badge/python-3.11%2B-blue)

Turn any set of git repos into a **team of AI agents** that take tickets from a task board, build them in isolated git worktrees, and **stop at a human review gate**. Agents never merge.

![BayAgentTeam architecture](docs/img/architecture.svg)

- **One engine, many projects.** A project is a folder of config, a *pack*. The core knows nothing about your product.
- **Agents are data.** A role is a markdown file: prompt, tools, model, runtime, skills, memory. Each project writes its own team.
- **Workflows are data.** Stages, routing and human gates are YAML, compiled to a [LangGraph](https://github.com/langchain-ai/langgraph) graph with checkpoints, so every ticket is resumable.
- **You stay in control.** The board is GitHub Issues, review is the PR page, decisions are comments: `/approve`, `/changes <text>`, `/reject`.
- **Built to scale out.** Postgres state shared by many runners, Langfuse traces, per-role models and runtimes.

**Contents:** [How a ticket flows](#how-a-ticket-flows) · [Quick start](#quick-start) · [Packs, roles and skills](#packs-roles-and-skills) · [Running it for real](#running-it-for-real) · [Using other models](#using-other-models) · [Safety model](#safety-model) · [Extending](#extending) · [Status](#status) · [Development](#development)

## How a ticket flows

![One ticket, start to finish](docs/img/workflow.svg)

Ticket states are the labels `agent:ready → working → review → done`, plus `blocked` and `waiting` (a model rate limit; it resumes by itself). Only the runner changes them. Decisions: a comment on the ticket decides every PR; a comment on one PR decides that PR; `/changes` reworks that repo's step and the steps that depend on it; a merged PR counts as approval, a closed unmerged PR as rejection.

## Quick start

You need Python 3.11+, `git`, [`gh`](https://cli.github.com) (logged in) and [Claude Code](https://code.claude.com) (logged in, **`ANTHROPIC_API_KEY` unset**). Other models: [see below](#using-other-models).

```bash
pip install git+https://github.com/rizal76/BayAgentTeam
bayagentteam init my-team --name myproj --owner <your-github-login> --board <you>/<board-repo>
cd my-team                      # edit project.yaml: repos, test commands
bayagentteam validate           # config, roles, skills, workflow graph
bayagentteam doctor             # tools, logins, one tiny model call
bayagentteam setup              # creates the agent:* labels on the board repo
bayagentteam ticket-new "Add a health endpoint" --labels repo:api
bayagentteam once --dry-run     # exercises the whole wiring, calls no model
bayagentteam once               # one real pass; `run` loops every poll_seconds
```

Then read the plan comment on the ticket, open the PR, and comment `/approve`, `/changes <text>` or `/reject` on the ticket or the PR. State defaults to a SQLite file, which is fine on one machine; for anything bigger use [Postgres](#state-postgres-or-sqlite).

## Packs, roles and skills

![A pack is a folder](docs/img/pack.svg)

| Thing | Where | Notes |
| --- | --- | --- |
| Pack | `project.yaml` | repos (path, kind, `test_cmd`, optional `github`), board, owner logins, limits, runtimes |
| Role | `roles/<name>.md` | `kind: chat` (no tools, returns text/JSON) or `worker` (edits one repo's worktree). `extends:` a library role; `+key` appends to a list |
| Skill | `skills/<name>/SKILL.md` | loaded into the prompt of **only the roles that list it**: `skills: [taste-design]`. Looked up in `<pack>/skills`, `~/.bayagentteam/library/skills`, then `~/.claude/skills` ([ADR 0014](docs/adr/0014-per-role-skills.md)) |
| Workflow | `workflows/<name>.yaml` | nodes + edges; picked per ticket by `when: {labels_any: [...]}`; the last rule is the default |
| Layers | pack > `~/.bayagentteam/library` > built-in | first match wins |
| Memory | notes scoped `owner` / `role` / `project` | written only by a validated curator after your `/changes` feedback; `memory list|forget|seed` |
| Knowledge | `markdown` folder or `http_rag` endpoint | top passages are added to a role's prompt |
| Web | `tools: [WebSearch, WebFetch]` on a chat role | read-only web access; a chat role gets no other tool ([ADR 0019](docs/adr/0019-chat-roles-read-the-web.md)) |

A role file:

```markdown
---
name: uiux
extends: uiux                       # start from the built-in designer
+skills: [taste-design, ui-ux-pro-max]
runtime: local                      # optional: a key of `runtimes:` in project.yaml
model: sonnet
---
You are the product designer. Colours only from brand/tokens.json. Propose, never build.
```

Each skill adds roughly 3-5k tokens to every call of that role, so list only what the role needs.

## Running it for real

### State: Postgres or SQLite

Runs, leases, usage, memory notes and the LangGraph checkpoints share one database ([ADR 0015](docs/adr/0015-postgres-state.md)).

| | SQLite (default) | Postgres |
| --- | --- | --- |
| Pick it | nothing, or `settings.db_path` | `BAT_DATABASE_URL=postgresql://user:pass@host:5432/db` (or `settings.database_url`) |
| Runners | one machine | many machines share one database; a ticket resumes on any of them |
| Leases | local clock | database clock, so skewed machines cannot both hold a lease |

```bash
createdb bayagentteam
export BAT_DATABASE_URL=postgresql://bat:secret@db.internal:5432/bayagentteam
bayagentteam doctor && bayagentteam run
bayagentteam migrate-state          # optional: copy an existing SQLite state (runs, usage, notes); safe to repeat
```

Tables are created on first start (advisory-locked, safe if two runners start together). There is no schema-migration tool yet. `migrate-state` only reads the SQLite file, so it doubles as your rollback copy.

**Don't have Postgres or Langfuse?** [`deploy/compose.yaml`](deploy/compose.yaml) starts both with podman or docker ([ADR 0018](docs/adr/0018-reference-deployment.md)):

```bash
deploy/gen-env.sh                                   # fresh secrets in ~/.bayagentteam/services/.env (mode 600)
podman compose -p bayagentteam -f deploy/compose.yaml --env-file ~/.bayagentteam/services/.env up -d
```

Postgres listens on `127.0.0.1:55433`, Langfuse on `127.0.0.1:3000`; nothing else is published.

### Tracing: Langfuse or a local file

```yaml
# project.yaml
adapters: {tracer: langfuse}        # jsonl (default) | langfuse | none
```
```bash
export LANGFUSE_PUBLIC_KEY=pk-lf-... LANGFUSE_SECRET_KEY=sk-lf-...
export LANGFUSE_BASE_URL=https://cloud.langfuse.com     # or your self-hosted URL
```

One trace per ticket run; each Claude call is a *generation* with model, tokens, cost and error level; graph nodes are spans; a human gate shows as a paused span, not an error. Spans go out over OTLP/HTTP ([ADR 0016](docs/adr/0016-langfuse-tracing.md)); tested against a self-hosted Langfuse 4.97. The local `traces.jsonl` is always written too, and a Langfuse outage never fails a run. Prompt and response text are not sent.

### Limits and parallelism

`limits.max_attempts`, `limits.worker_max_turns`, `limits.max_usage_per_ticket` (estimated USD cap), `runtime.max_parallel`, `runtime.rate_limit_wait_minutes`. `validate` checks the pack and `doctor` checks tools, logins, runtimes and one live call.

## Using other models

By default every call goes through the **Claude Code CLI on your own subscription**. Three ways to use something else ([ADR 0017](docs/adr/0017-other-models.md)). Pick by what the role must do:

| Need | Use | Tools / worktree edits | Verified |
| --- | --- | --- | --- |
| Workers on a non-Claude model, or no subscription | **A. Claude Code through a gateway** | yes | against the real CLI and a probe server |
| Plan / review / coach / curator on OpenAI, Ollama, vLLM, OpenRouter... | **B. `openai_compat` runtime** | no (chat roles only) | against a fake server |
| Another agent CLI (Codex, Gemini CLI, aider) | **C. Write a runtime adapter** | whatever the CLI does | not provided |

### A. Claude Code through a gateway

Claude Code still runs the agent loop (tools, edits, worktrees); a gateway such as [LiteLLM](https://github.com/BerriAI/litellm) or OpenRouter maps the `model:` name to any backend model.

```yaml
# project.yaml: the default runtime goes through the gateway
runtime:
  env:
    ANTHROPIC_BASE_URL: http://localhost:4000
    ANTHROPIC_AUTH_TOKEN: ${LITELLM_KEY}
```

Or only for some roles, keeping the subscription for the rest:

```yaml
runtimes:
  gw: {type: claude_cli, env: {ANTHROPIC_BASE_URL: "http://localhost:4000", ANTHROPIC_AUTH_TOKEN: "${LITELLM_KEY}"}}
```
```markdown
---
name: backend
extends: backend
runtime: gw
model: qwen3-coder          # whatever name your gateway serves
---
```

Bedrock and Vertex work the same way through `env` (`CLAUDE_CODE_USE_BEDROCK: "1"` plus your cloud credentials); that plumbing is in place but was not run against those clouds.

> A runtime with `env` gets its own empty Claude config directory. Without that, the CLI sends your **stored subscription login** to whatever `ANTHROPIC_BASE_URL` points at, ignoring the token you configured. A plain `ANTHROPIC_API_KEY` is not supported.

The curator and `doctor` use the aliases `haiku`/`sonnet`; make your gateway map them.

### B. Any OpenAI-compatible endpoint, for chat roles

```yaml
runtimes:
  local:  {type: openai_compat, base_url: "http://localhost:11434/v1"}                      # Ollama
  openai: {type: openai_compat, base_url: "https://api.openai.com/v1", api_key_env: OPENAI_API_KEY}
  router: {type: openai_compat, base_url: "https://openrouter.ai/api/v1", api_key_env: OPENROUTER_API_KEY}
```
```markdown
---
name: coach
kind: chat
runtime: local
model: llama3.1:8b          # a name that endpoint serves, not sonnet/opus/haiku
---
```

Structured output (the planner's JSON plan) uses `response_format: json_schema`, so the server must honour it; otherwise the step fails as `schema_invalid` instead of guessing. `validate` rejects a worker role on this runtime and a Claude alias as its model.

A good mix: the planner and reviewer on a cheap or local model, workers on Claude Code.

### C. Another agent CLI

Implement the `runtime` port: a class built as `Cls(cfg, spec=None)` with `run(RunRequest) -> RunResult` and `check() -> AuthStatus` (`adapters/openai_compat.py` is a 70-line example), and register it:

```toml
[project.entry-points."bayagentteam.adapters"]
"runtime:codex" = "my_pkg.codex_runtime:CodexRuntime"
```

Then `runtimes: {x: {type: codex}}` and `runtime: x` on a role.

## Safety model

Guards sit outside the model. Branch protection is the real wall: protect your base branches and the runner cannot bypass it.

- Workers cannot push: the **runner** pushes the ticket branch. Per-role tool allow- and deny-lists, a turn limit, a usage cap.
- Only issues from `owner.github_logins` are picked up, and only those logins' comments count as decisions. The runner's own comments carry a hidden marker and are never read as commands.
- Ticket text, docs and notes reach the model as data. Every write is idempotent (keys in comments, PR looked up by branch).
- A worker that edits another repo's worktree fails its step. A failed node blocks the ticket and posts the error tail.
- Claude runs are hermetic: they ignore your personal hooks, plugins and MCP servers (ADR 0002), which cut a trivial call from about 166k to about 3k tokens.
- A gateway runtime never sees your subscription login (ADR 0017).

## Extending

1. **Configure**: add a role, a skill, a workflow, a pack. No code.
2. **Plug in** an adapter: entry point group `bayagentteam.adapters`, name `"<port>:<name>"` (ports: `task_backend`, `code_host`, `workspace`, `runtime`, `notifier`, `tracer`).
3. **Add a node**: entry point group `bayagentteam.nodes`, a class with `name`, `outcomes`, `run(state, ctx, spec)` and `outcome(...)`.

`bayagentteam.testing.fakes` has an in-memory board, code host and scriptable runtime for testing your pack. The diagrams above are generated from JSON in [`docs/diagrams`](docs/diagrams) with [Archify](https://github.com/tt-a1i/archify) (`finalize`, then `export-svg.mjs`).

## Status

Built and tested: the engine, SDLC and chat workflows, multi-repo tickets with per-PR decisions, local-branch mode, memory, per-role skills, GitHub adapters, Claude CLI runtime (subscription or gateway), OpenAI-compatible runtime, Postgres and SQLite state, JSONL and Langfuse tracing, `validate` / `doctor` / `once` / `run`.

Honest limits: Langfuse was verified on a self-hosted 4.x server only (not Langfuse Cloud, not the Bearer-auth path); Bedrock/Vertex passthrough and non-Claude models through a gateway were not run end to end; there is no schema-migration tool; Postgres reconnect retries a statement once. Not built: webhooks, Claude Agent SDK adapter, local embeddings, MCP grants per role, per-repo leases, cross-repo integration checks ([ADR 0013](docs/adr/0013-v0-1-scope-and-known-gaps.md)).

**Personal use.** Subscription mode runs under *your own* Claude login on *your own* machine. Anthropic's terms restrict offering claude.ai login in third-party products; check the current terms for your plan before running unattended, or use a gateway / cloud provider.

Design decisions: [`docs/adr/`](docs/adr) (19 ADRs). As-built architecture: [`docs/architecture.md`](docs/architecture.md).

## Development

```bash
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/python -m pytest                                  # SQLite, no network
BAT_TEST_DATABASE_URL=postgresql://you@localhost/bat_test .venv/bin/python -m pytest   # same suite on Postgres, one schema per test
BAT_E2E_BOARD=you/board BAT_E2E_REPO=you/sandbox BAT_E2E_REPO_PATH=/clone BAT_E2E_OWNER=you .venv/bin/python -m pytest -m e2e   # real GitHub
LANGFUSE_BASE_URL=http://127.0.0.1:3000 LANGFUSE_PUBLIC_KEY=pk-lf-... LANGFUSE_SECRET_KEY=sk-lf-... .venv/bin/python -m pytest -m live   # real Langfuse
```

CI runs the suite on SQLite and on a Postgres 17 service.

## License

[MIT](LICENSE)
