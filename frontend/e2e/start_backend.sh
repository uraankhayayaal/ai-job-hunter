#!/usr/bin/env bash
# E2E backend: isolated Postgres DB (jobhunter_e2e) + alembic + uvicorn on a
# dedicated port (8010) so it never collides with the dev stack (8001/3001).
# Launched by Playwright webServer (frontend/playwright.config.ts).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"

# Local dev Postgres creds (if present); E2E_* always win over these.
if [[ -f .env.dev ]]; then
  set -a
  # shellcheck disable=SC1091
  . ./.env.dev
  set +a
fi

export POSTGRES_HOST="${E2E_POSTGRES_HOST:-${POSTGRES_HOST:-127.0.0.1}}"
export POSTGRES_PORT="${E2E_POSTGRES_PORT:-${POSTGRES_PORT:-5433}}"
export POSTGRES_USER="${E2E_POSTGRES_USER:-${POSTGRES_USER:-jobhunter}}"
export POSTGRES_PASSWORD="${E2E_POSTGRES_PASSWORD:-${POSTGRES_PASSWORD:-jobhunter}}"
# Isolated E2E schema — never the dev `jobhunter` database.
export POSTGRES_DB="${E2E_POSTGRES_DB:-jobhunter_e2e}"

export ENV=dev
export TZ=Europe/Moscow
export JWT_SECRET="${E2E_JWT_SECRET:-${JWT_SECRET:-e2e-jwt-secret-change-me}}"
export FERNET_KEY="${E2E_FERNET_KEY:-${FERNET_KEY:-}}"
export CORS_ORIGINS='["http://localhost:3010","http://127.0.0.1:3010"]'
export API_HOST=127.0.0.1
export API_PORT="${E2E_BACKEND_PORT:-8010}"
export LOG_LEVEL="${E2E_LOG_LEVEL:-INFO}"

# Create the E2E database, then migrate its schema.
.venv/bin/python3 frontend/e2e/ensure_db.py
.venv/bin/alembic -c backend/alembic.ini upgrade head

exec .venv/bin/uvicorn backend.app.main:app --host "$API_HOST" --port "$API_PORT"
