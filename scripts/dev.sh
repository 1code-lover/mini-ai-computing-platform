#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if ! command -v uv >/dev/null 2>&1; then
  echo "uv not found: https://docs.astral.sh/uv/" >&2
  exit 1
fi

uv sync --python 3.12
(cd frontend && { [ -d node_modules ] || npm ci; npm run build; })
# Default to loopback because this demo has no authentication. Set BIND_HOST=0.0.0.0 explicitly for LAN access.
exec uv run uvicorn backend.app.main:app --host "${BIND_HOST:-127.0.0.1}" --port "${PORT:-8000}" --workers 1 "$@"
