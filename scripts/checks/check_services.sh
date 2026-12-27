#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../../services"

check_worker() (
  set -e
  cd worker
  uv sync -q --locked
  uv run ruff format --check .
  uv run ruff check .
  uv run pyright
  uv run pytest -q
)

check_api() (
  set -e
  cd api
  npm ci --ignore-scripts --no-audit --no-fund
  npm run check
)

case "${1:-}" in
  worker) check_worker ;;
  api) check_api ;;
  *) echo "usage: $0 worker|api" >&2; exit 2 ;;
esac
