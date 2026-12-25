#!/bin/bash
set -euo pipefail

cd /app

# Celery-воркер (этап 9, инкремент 9): отдельный процесс исполнения джобов.
# Миграции схемы выполняет сервис api (worker стартует после healthy api).
if [ "${CELERY_WORKER:-0}" = "1" ]; then
  exec celery -A backend.app.celery_app worker \
    --loglevel="${LOG_LEVEL:-INFO}" \
    --concurrency="${WORKER_CONCURRENCY:-1}"
fi

# миграции схемы перед стартом API
alembic -c backend/alembic.ini upgrade head

# UVICORN_EXTRA_ARGS — доп. аргументы (dev: --reload), см. docker-compose.dev.yml
exec uvicorn backend.app.main:app \
  --host "${API_HOST:-0.0.0.0}" \
  --port "${API_PORT:-8000}" \
  ${UVICORN_EXTRA_ARGS:-}
