#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if ! command -v uv >/dev/null 2>&1; then
  echo "uv not found: https://docs.astral.sh/uv/" >&2
  exit 1
fi

uv sync --python 3.12
if [ ! -f frontend/dist/index.html ]; then
  (cd frontend && npm ci && npm run build)
fi
exec uv run uvicorn backend.app.main:app --host 0.0.0.0 --port "${PORT:-8000}" --workers 1 "$@"
