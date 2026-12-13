# BayAgentTeam

Turn any set of git repos into a **team of AI agents** that take tickets from a task board, build them in isolated git worktrees, and **stop at a human review gate**. Agents never merge.

- **One engine, many projects.** A project is a folder of config (a *pack*): `project.yaml`, `workflows/*.yaml`, `roles/*.md`. The core knows nothing about any one product.
- **Roles are data.** A role is a prompt, a tool allow-list, a model and a memory scope in a markdown file. Each project writes its own agents, so a "backend" in one project can differ from another's.
- **The workflow is data.** Stages, routing and the human gate are declared in YAML and compiled to a [LangGraph](https://github.com/langchain-ai/langgraph) graph with checkpoints, so every ticket is resumable.
- **Runs on your Claude subscription.** Every model call goes through the Claude Code CLI you are already signed in to. No API key.
- **You stay in control.** The board is GitHub Issues, the review is the PR page, decisions are comments: `/approve`, `/changes <text>`, `/reject`.

```
ticket (agent:ready) ─► plan ─► [gate if risky] ─► per repo: implement ► test ► commit ─► review ─► open PRs ─► OWNER GATE ─► done
                                                      ▲_____ retry on failing tests (attempt limit → blocked)         │
                                                      └────────────────── /changes <text> ◄──────────────────────────┘
```

## Quick start

Needs Python 3.11+, `git`, [`gh`](https://cli.github.com) (logged in) and [Claude Code](https://code.claude.com) (logged in, **`ANTHROPIC_API_KEY` unset**).

```bash
pip install git+https://github.com/rizal76/BayAgentTeam
bayagentteam init my-team --name myproj --owner <your-github-login> --board <you>/<board-repo>
cd my-team          # edit project.yaml: repos, test commands
bayagentteam validate
bayagentteam doctor            # tools, login, one tiny model call
bayagentteam setup             # creates the agent:* labels on the board repo
bayagentteam ticket-new "Add a health endpoint" --labels repo:api
bayagentteam once --dry-run    # smoke the whole wiring with no model call
bayagentteam once              # one real pass; `run` loops every poll_seconds
```

Then open the PR, read the plan comment on the ticket, and comment `/approve`, `/changes <text>` or `/reject` on the ticket or on a PR.

## Concepts

| Thing | Where | Notes |
| --- | --- | --- |
| Pack | `project.yaml` | repos (path, kind, `test_cmd`, optional `github`), board, owner logins, limits |
| Role | `roles/<name>.md` | `kind: chat` (no tools, returns text/JSON) or `worker` (edits one repo's worktree). `extends:` a library role; `+key` appends to a list; `skills: [name]` loads those skills into this role only (ADR 0014) |
| Workflow | `workflows/<name>.yaml` | nodes + edges; picked per ticket by `when: {labels_any: [...]}`; the last rule is the default |
| Layers | pack > `~/.bayagentteam/library` > built-in | first match wins |
| Memory | SQLite notes, scopes `owner` / `role` / `project` | written only by a validated curator after your `/changes` feedback; `memory list|forget|seed` |
| Knowledge | `markdown` folder or `http_rag` endpoint | top passages are added to a role's prompt |

Ticket states are the labels `agent:ready → working → review → done`, plus `blocked` and `waiting` (rate limit). Only the runner changes them.

## Safety model

Guards sit outside the model. Branch protection is the real wall: protect your base branches and the runner cannot bypass it.

- Workers cannot push: the **runner** pushes the ticket branch. Tool allow-lists and deny-lists per role, a turn limit, a usage cap.
- Only issues from `owner.github_logins` are picked up, and only those logins' comments count as decisions. The runner's own comments carry a hidden marker and are never read as commands.
- Ticket text, docs and notes are passed to the model as data. Every write is idempotent (keys in comments, PR looked up by branch).
- A worker that edits another repo's worktree fails its step. A failed node blocks the ticket and posts the error tail.
- Runs are hermetic: they ignore your personal Claude hooks, plugins and MCP servers (ADR 0002).

## Extending

1. **Configure**: add a role file, change a workflow, add a pack. No code.
2. **Plug in** an adapter: entry point group `bayagentteam.adapters`, name `"<port>:<name>"` (ports: `task_backend`, `code_host`, `workspace`, `runtime`, `notifier`, `tracer`).
3. **Add a node**: entry point group `bayagentteam.nodes`, a class with `name`, `outcomes`, `run(state, ctx, spec)` and `outcome(...)`.

`bayagentteam.testing.fakes` has an in-memory board, code host and scriptable Claude runtime for testing your pack.

## Status: v0.1

Built and tested: the engine, SDLC and chat workflows, multi-repo tickets with per-PR decisions, local-branch mode, memory, GitHub adapters, Claude CLI runtime, `validate` / `doctor` / `once` / `run`. 34 unit and graph tests, plus an end-to-end test against real private GitHub repos (`pytest -m e2e`, see `tests/e2e`). The model-backed path was run once end to end on a sandbox repo.

Not in v0.1 (see [ADR 0013](docs/adr/0013-v0-1-scope-and-known-gaps.md)): Postgres, Langfuse, webhooks, Claude Agent SDK adapter, local embeddings, MCP grants per role, per-repo leases, cross-repo integration checks.

**Personal use.** This runs under *your own* Claude login on *your own* machine. Anthropic's terms restrict offering claude.ai login in third-party products; check the current terms for your plan before running unattended.

Design decisions: [`docs/adr/`](docs/adr). As-built architecture: [`docs/architecture.md`](docs/architecture.md).

## Development

```bash
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/python -m pytest                      # unit + graph tests, no network
BAT_E2E_BOARD=you/board BAT_E2E_REPO=you/sandbox BAT_E2E_REPO_PATH=/clone BAT_E2E_OWNER=you .venv/bin/python -m pytest -m e2e
```

## License

[MIT](LICENSE)
