# ADR 0017: Other models: gateways and OpenAI-compatible runtimes

Status: Accepted · Date: 2026-12-14 · Extends [0002](0002-claude-cli-hermetic-subscription.md)

## Context
ADR 0002 runs everything through the Claude Code CLI on the owner's subscription. Users also want other models, and a large deployment may not use a subscription at all.

## Decision
Three ways, from most to least capable:
1. **Claude Code CLI through a gateway.** `runtime.env` (or `runtimes.<name>.env` for one runtime) is added to the CLI's environment: `ANTHROPIC_BASE_URL` + `ANTHROPIC_AUTH_TOKEN` for a gateway (LiteLLM, OpenRouter, a corporate proxy), or `CLAUDE_CODE_USE_BEDROCK` / `CLAUDE_CODE_USE_VERTEX` and cloud credentials. Tools, worktrees and workers all work, because Claude Code still drives the loop; the gateway maps `model:` to any backend model.
2. **`openai_compat` runtime** (`runtimes.<name>: {type: openai_compat, base_url, api_key_env}`): any `/chat/completions` endpoint, for **chat roles** (plan, review, coach, curator). It has no tools, so `validate` rejects a worker role on it.
3. **A new adapter** for another agent CLI (Codex, Gemini CLI, aider): implement the `runtime` port and register it as an entry point.

A role picks a runtime with `runtime: <name>` and a model with `model:`. No `runtime:` means the default.

## Security finding that shaped this
Pointing `ANTHROPIC_BASE_URL` at another host while the owner is logged in made the real CLI send the **stored subscription OAuth token** to that host, ignoring the configured token. So any runtime with `env` now gets its own empty `CLAUDE_CONFIG_DIR` (`<work_root>/<project>/claude-config-gateway`): the subscription login is never reachable from a gateway runtime. Verified against the real binary with a local probe server.

## Consequences
- A plain `ANTHROPIC_API_KEY` is **not** supported (the CLI ignores it in a fresh config dir, and we cannot prove otherwise); use a gateway token or Bedrock/Vertex. `auth.mode` stays `subscription`.
- The curator and `doctor` use the model aliases `haiku`/`sonnet`; a gateway must map them.
- `openai_compat` JSON-schema output depends on the server honouring `response_format: json_schema`; otherwise the call fails as `schema_invalid` rather than guessing.
- Bedrock/Vertex env passthrough is plumbing only; it was not run against those clouds.
