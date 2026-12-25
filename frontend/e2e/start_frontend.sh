#!/usr/bin/env bash
# E2E frontend: `next dev` on a dedicated port (3010) pointing at the E2E
# backend (8010). Launched by Playwright webServer (frontend/playwright.config.ts).
set -euo pipefail

FRONTEND_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$FRONTEND_DIR"

BACKEND_PORT="${E2E_BACKEND_PORT:-8010}"
FRONTEND_PORT="${E2E_FRONTEND_PORT:-3010}"

# Client bundle reads NEXT_PUBLIC_API_URL at compile time; point it at the E2E backend.
export NEXT_PUBLIC_API_URL="http://localhost:${BACKEND_PORT}"
export WEB_PORT="${FRONTEND_PORT}"

exec npm run dev
