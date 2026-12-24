# Этап 1: Архитектурная база

> Статус: готово (локальная приёмка) · Оценка: 1–2 нед. · Зависимости: — (первый этап)
> Источник: новый этап — предпосылка Фаз 0–5 `product_plan.md`
> Локальная приёмка: 2026-12-24 — стек healthy (postgres/redis/api/web/browser),
> `/healthz`+`/readyz`+CDP зелёные, JSON-логи, alembic-миграция применена,
> ruff/mypy/lint-imports/pytest зелёные, dev hot-reload работает.
> Остались: CI на PR и автодеплой (требуют push в GitHub + секреты деплоя).

## Цель

Построить «стартовую площадку»: монорепо с разделёнными слоями (фронтенд / бэкенд / данные / ядро),
грамотный docker-compose, файлы окружения (`.env.dev` / `.env.test` / `.env.prod`),
автосборку с автотестами и автодеплой. Все последующие этапы строятся на этом.

## Задачи

### 1. Структура репозитория (разделение слоёв)
- [x] Целевая раскладка:
  ```
  ai-job-hunter/
  ├── core/          # Python-библиотека: домен (пайплайн, storage, LLM, sources)
  ├── backend/       # FastAPI: HTTP API, auth, job runner, SSE (использует core)
  ├── frontend/      # Next.js: лэндинг + ЛК (общается с бэкендом только через REST/SSE)
  ├── infra/         # docker, compose, CI/CD
  ├── scripts/       # legacy: личный пайплайн (пока; этап 2 переносит в core)
  ├── data/          # персональные данные (gitignored)
  ├── docs/ plans/ references/
  ```
- [x] Правила зависимостей (без обратных импортов):
  - `frontend → backend`: только HTTP (REST/SSE), никаких Python-импортов
  - `backend → core`: импорт
  - `core → Postgres/Redis`: через интерфейсы (storage, очередь); core не знает про FastAPI/Next
- [x] Контроль правил: import-linter (контрактные тесты) — 2 контракта: `backend→core` ок, `core` не знает FastAPI
- [x] `pyproject.toml` в корне: ruff, mypy, pytest (testpaths, fixtures)

### 2. Docker
- [x] Мультистейдж-Dockerfile: `backend/Dockerfile`, `frontend/Dockerfile`; браузер — `infra/docker/browser/` (образ `hh-playwright-browser:local` переиспользуется)
- [x] `docker-compose.yml` (+ `docker-compose.dev.yml` для dev-оверрайдов):
  - сервисы: `postgres`, `redis`, `api`, `web`, `browser` (пул браузеров — этап 4; пока один)
  - `healthcheck` у каждого сервиса; `depends_on: condition: service_healthy`
  - именованные volumes (pgdata, redisdata, профили браузеров); наружу — только `web` (:3000) и vnc в dev
- [x] Не-root пользователь в образах (api=appuser, web=node, browser=pwuser); единое логирование (stdout), `TZ`

### 3. Файлы окружения
- [x] `.env.example` — в git, все переменные задокументированы (единственный env в репо)
- [x] `.env.dev` — разработка: локальные postgres/redis, debug, подробные логи
- [x] `.env.test` — CI: тестовая БД, быстрые таймауты, детерминированность
- [x] `.env.prod` — продакшен: строго (без debug, строгий CORS, боевые URL)
- [x] `.env.dev/.env.test/.env.prod` — в `.gitignore`; compose подключает `env_file:` по сервисам
- [x] Секреты (`JWT_SECRET`, `FERNET_KEY`, `DB_PASSWORD`) — генерируются `infra/scripts/gen_secrets.py`, в git не попадают
- [x] Fail-fast валидация при старте: нет обязательной переменной → понятная ошибка (pydantic-settings)

### 4. CI/CD (автосборка + автотесты + автодеплой)
> Замечание: workflow-файлы лежат в `.github/workflows/` (стандартное расположение
> для GitHub Actions), а не в `infra/ci/` — из последнего GitHub Actions не запускается.
- [x] `.github/workflows/ci.yml` (GitHub Actions), на push/PR:
  - backend + core: ruff → mypy → lint-imports → pytest (legacy-тесты через subprocess)
  - frontend: eslint → tsc → `next build`
  - docker build образов (api, web, browser) — без пуша на PR
- [x] Перевод `scripts/test_*.py` (9 наборов) → pytest (`tests/test_legacy_scripts.py`, testpaths=tests); локально зелёный сьют
- [x] `.github/workflows/deploy.yml`:
  - push в `main` → build & push образов (ghcr) → автодеплой в dev (compose на сервере)
  - тег `v*` → деплой в prod (manual approval)
  - перед стартом api: `alembic upgrade head` (в entrypoint)
  - post-deploy smoke: `/healthz`, `/readyz` (регистрация + headless-цикл — по мере этапов 2–3)
- [x] Целевая площадка деплоя: compose+ssh (зафиксировано в `docs/architecture.md`)

### 5. Скелет приложений
- [x] `backend/app/main.py`: FastAPI, `/healthz`, `/readyz` (проверка БД), JSON-логи (`logging_config.py`, импорт-тайм — работает и в reload-сабпроцессах), CORS из env
- [x] `frontend/`: скелет Next.js (app router), `/healthz`, API-клиент (base URL из env)
- [x] Alembic: начальная миграция (таблица `meta`); `alembic upgrade head` в entrypoint api
- [x] `docs/architecture.md`: слои, правила зависимостей, топология compose, env-файлы, схема деплоя (+ firewall для api host-сети)

## Критерии приёмки
- [x] Чистый клон: `cp .env.example .env.dev && docker compose up` → все сервисы healthy, web :3000, api :8000
  (локально проверено с `--env-file .env.dev` из-за занятых портов хоста; на чистой машине дефолтные порты 5432/6379/8000/3000 свободны)
- [ ] CI на PR: lint + typecheck + тесты + сборка — зелёные (ожидает push в GitHub; локально ruff/mypy/lint-imports/pytest/eslint/tsc/build зелёные)
- [ ] Push в `main` → автодеплой в dev, smoke-тесты зелёные (ожидает push + секреты деплоя: GHCR token, SSH)
- [x] Нет кросс-слоевых импортов (контракт import-linter проходит: 2 контракта, 0 нарушений)
- [x] Личный пайплайн (`scripts/` + `data/`) продолжает работать (9 legacy-тестов зелёные, `status.py` работает)

## Риски и заметки
- Не ломать личный пайплайн при рефакторинге — он должен жить до этапа 2 (перенос scripts в core).
- Площадка деплоя (compose vs k8s) — решить в начале этапа, влияет на CI.
- Браузерский контейнер пока остаётся один (один профиль); мульти-тенантность — этап 4.
