#!/usr/bin/env bash
set -euo pipefail

HOST="${MAAS_HOST:-0.0.0.0}"
PORT="${MAAS_PORT:-8080}"

echo "[maas-gateway] Running Alembic migrations..."
uv run alembic upgrade head

echo "[maas-gateway] Starting uvicorn on ${HOST}:${PORT}..."
exec uv run uvicorn maas_gateway.main:create_app --factory --host "${HOST}" --port "${PORT}"
