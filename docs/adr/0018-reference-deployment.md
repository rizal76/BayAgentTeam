# ADR 0018: A reference deployment for Postgres and Langfuse

Status: Accepted · Date: 2026-12-14

## Context
ADRs 0015 and 0016 need services. Asking every user to assemble Langfuse (web, worker, Postgres, ClickHouse, Redis, MinIO) from its stock compose file is error-prone: that file publishes Postgres on host port 5432, which collides with a developer's own Postgres, and ships `CHANGEME` default secrets.

## Decision
`deploy/compose.yaml` runs BayAgentTeam's Postgres and Langfuse v4 with podman or docker compose.
- Only two ports are published, both on `127.0.0.1`: Postgres (`BAT_PG_PORT`, default 55433) and Langfuse (`LANGFUSE_PORT`, default 3000). Langfuse's own Postgres, ClickHouse, Redis and MinIO are private to the compose network.
- No default secrets: every secret is `${VAR:?}`. `deploy/gen-env.sh` writes `~/.bayagentteam/services/.env` (mode 600) with fresh random values and refuses to overwrite it. It also pre-creates the Langfuse org, project, API keys and an admin user (`LANGFUSE_INIT_*`), so the runner can trace on first start. The admin email is `admin@bayagentteam.local`, not a personal address.
- `restart: unless-stopped`, named volumes. Volumes survive `compose down`; `down -v` deletes data.
- The runner needs three values from that file (database URL, Langfuse keys). A wrapper should export just those, not the whole file (K0008 does).
- Agent subprocesses never inherit `BAT_DATABASE_URL` or `LANGFUSE_SECRET_KEY` (`PRIVATE_ENV` in `claude_cli.py`).

## Verified
Podman 6.1 on macOS (a 4 GB VM): all seven containers healthy, about 2.6 GB used. First start downloads roughly 1.5 GB and took about 9 minutes. Docker was not used.

## Consequences
- ClickHouse and the Langfuse worker are the heavy parts; give the VM at least 4 GB.
- The compose file is ours, so Langfuse upgrades (new env vars) need a manual diff against the upstream file.
- Admin password and API keys live in plain text in the env file. Fine for a local machine; use a secret manager elsewhere.
