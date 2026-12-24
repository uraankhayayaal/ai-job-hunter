#!/bin/bash
set -euo pipefail

cd /app

# миграции схемы перед стартом API
alembic -c backend/alembic.ini upgrade head

# UVICORN_EXTRA_ARGS — доп. аргументы (dev: --reload), см. docker-compose.dev.yml
exec uvicorn backend.app.main:app \
  --host "${API_HOST:-0.0.0.0}" \
  --port "${API_PORT:-8000}" \
  ${UVICORN_EXTRA_ARGS:-}
