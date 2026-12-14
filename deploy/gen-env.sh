#!/usr/bin/env bash
# Writes ~/.bayagentteam/services/.env (mode 600) with fresh random secrets. Refuses to overwrite an existing file.
set -euo pipefail
dir="${1:-$HOME/.bayagentteam/services}"; f="$dir/.env"
[ -e "$f" ] && { echo "$f exists; delete it first if you really want new secrets (the databases keep the old ones)" >&2; exit 1; }
mkdir -p "$dir"; umask 077
r() { openssl rand -hex "$1"; }
cat > "$f" <<ENV
BAT_PG_PASSWORD=$(r 16)
BAT_PG_PORT=55433
LANGFUSE_PORT=3000
LANGFUSE_PG_PASSWORD=$(r 16)
LANGFUSE_SALT=$(r 16)
LANGFUSE_ENCRYPTION_KEY=$(r 32)
LANGFUSE_NEXTAUTH_SECRET=$(r 16)
CLICKHOUSE_PASSWORD=$(r 16)
REDIS_AUTH=$(r 16)
MINIO_PASSWORD=$(r 16)
LANGFUSE_PUBLIC_KEY=pk-lf-$(uuidgen | tr 'A-Z' 'a-z')
LANGFUSE_SECRET_KEY=sk-lf-$(uuidgen | tr 'A-Z' 'a-z')
LANGFUSE_ADMIN_PASSWORD=$(r 12)
ENV
echo "wrote $f (mode 600). BAT_DATABASE_URL=postgresql://bat:<BAT_PG_PASSWORD>@127.0.0.1:55433/bayagentteam"
