# Этап 9: Монетизация + open-core + масштабирование

> Статус: готово (self-host-приёмка — симуляция, инкремент 15; остаток: ручной прогон на реальном чистом сервере) · Оценка: 2+ нед. · Зависимости: этап 6 (этапы 7–8 опциональны)
> Источник: `product_plan.md`, Фаза 5 + §7.5.4
> Инкремент 1 (ядро биллинга): готово — тарифы, подписка trial/pro, ЮKassa (платёж + webhook), метринг, enforcement лимитов
> Инкремент 2 (дефолтная модель + баланс): готово — дефолтная модель платформы (BYO > платформа), баланс токенов (token_balance), начисление trial/pro, списание за цикл
> Инкремент 3 (топ-апы токенов): готово — каталог пакетов (config), платёж за пакет (POST /billing/topup), webhook `token_topup` → add_tokens, идемпотентность webhook по payment_id (processed_payments)
> Инкремент 4 (UI «Тариф и оплата»): готово — страница `/lk/billing` + `BillingPanel` (тариф/лимиты/баланс, покупка Pro и топ-апов → редирект в ЮKassa, автообновление после возврата), `pro_price_rub` в `/billing/subscription`, `billing_return_url` → `/lk/billing`
> Инкремент 5 (фискальные чеки 54-ФЗ): готово — чек на успешный платёж (webhook → ЮKassa Receipts API), таблица `receipts` (дедуп по payment_id, status pending/sent/failed), email покупателя из users, сбой чека не ломает обработку платежа
> Инкремент 6 (open-core / self-host): готово — флаг `BILLING_ENABLED` (self-host: безлимит, шлюз выключен), обход лимитов (`backend/app/limits.py`), billing-роутер адаптирован (синтетическая pro-подписка, пустые пакеты, 503 на subscribe/topup/webhook), фронтенд «Self-host» (бейдж, ∞ резюме, без Pro/топ-апов), `LICENSE` (MIT) + проприетарные маркеры в billing-файлах, `.env.selfhost.example` + `docs/selfhost.md`, тесты self-host/SaaS
> Инкремент 7 (мониторинг и алерты): готово — таблица `system_events` (миграция 0013) + `core/metrics.py` (MetricsStore: record/summary/recent/count_in_window, source_from_error), захуки `runner.py` (captcha/source_error/job_done/job_failed → метрики + алерты), `backend/app/alerting.py` (AlertService: пороги + кулдаун, каналы telegram/email, build_senders), публичный роутер `/monitoring/{status,metrics,events}` (без авторизации), статус-страница `/status` (frontend, автообновление 30 c), настройки `alerts_*` в `.env.example`/`.env.selfhost.example`, тесты (test_metrics, test_alerting, test_monitoring_api, frontend status)
> Инкремент 8 (бэкапы/DR): готово — `core/backup.py` (manifest sha256/size, verify, prune_old, tar профиля, pg_dump/pg_restore direct и docker-режимы, атомарный create_backup, restore с верификацией), `infra/scripts/backup.py` (CLI backup/restore/verify, `--keep`, env POSTGRES_*/BROWSER_PROFILE_DIR/BACKUP_PG_CONTAINER), `tests/test_backup.py` (22 теста, включая интеграционный Postgres round-trip: dump → drop → restore → проверка строк), доки (`docs/selfhost.md` «Бэкапы и восстановление (DR)», `docs/architecture.md` §13)
> Инкремент 9 (горизонтальные воркеры): готово — `RUNNER_MODE=process|celery` (config), общая логика исполнения `runner.py::execute_job` (in-process раннер + Celery-задача `tasks.py::run_job`), `celery_app.py` (broker=Redis), `events_bus.py` (NullBus/RedisEventBus, канал `job_events`, nudge-паттерн: Postgres — источник истины, pub/sub — только будит SSE; сбой шины → fallback в опрос БД), SSE-эндпоинт с шиной + fallback, `entrypoint.sh` (`CELERY_WORKER=1` → celery worker без alembic), compose-сервис `worker` (стартует после healthy api), `WORKER_CONCURRENCY`, `tests/test_worker.py` (14 тестов: execute_job, dispatch, eager-задача, шины, SSE), доки (`.env*.example`, `docs/architecture.md` §14, `docs/selfhost.md`)
> Инкремент 10 (плагинная фреймворк): готово — реестр источников + версионирование контракта `JobSource` (`core/sources/registry.py`: `register_source`/`get_source`/`list_sources`/`get_registered`, `SOURCE_API_VERSION`/`SUPPORTED_API_VERSIONS`, `SourceVersionError`), саморегистрация встроенных адаптеров `@register_source` (hh/habr/getmatch/manual), `api_version` в `JobSource`, `core/sources/__init__.py` (re-export реестра + триггер саморегистрации), `tests/test_source_registry.py` (21 тест: саморегистрация, фабрика через реестр, discovery ±capabilities, сторонний адаптер, версионирование/неподдерживаемая версия, валидация), доки (`docs/adapters.md`, `docs/architecture.md` §15)
> Инкремент 11 (152-ФЗ: согласие + удаление + локализация): готово — явное согласие при регистрации (`RegisterRequest.consent`, дефолт `True`, явный `false` → 422; фиксация `User.consent_at`/`consent_tos_version`, `Settings.tos_version`, миграция 0014), право на удаление (ст. 21) — `DELETE /auth/account` (204) + `backend/app/account_service.py` (каскад: 17 таблиц по `user_id` + `job_events` через `jobs`), фронтенд (чекбокс согласия на `/register`, Настройки → Аккаунт с подтверждением), локализация (ст. 18) — доки (`docs/architecture.md` §16, ToS §3), тесты (test_api_auth: consent + удаление)
> Инкремент 12 (ценообразование): готово — закрыт вопрос §5.1 (решение `product_plan.md` §5.6): Pro **990 ₽/мес** (только месячная, без годовой), Trial бесплатно (1 резюме, 1 день, 100k токенов), при активации Pro +1M токенов, топ-апы 100k=290/500k=990/2m=3490 ₽; обновлены `config.py`/`.env.example` (убраны «плейсхолдеры до §5.1»), лендинг (реальные цены Pro вместо «Скоро»)
> Инкремент 15 (self-host-валидация): готово — симуляция установки с чистого сервера (свежий клон → `.env.selfhost.example` → `.env.dev` + `gen_secrets.py` → каталоги браузера uid 1000 → `docker compose --env-file .env.dev config`); найден и исправлен разрыв интерполяции env (интерполяция compose не читает цель `env_file`: без `--env-file` секреты пустые, порты/пути — дефолты) — все команды `docker compose` в доках теперь с `--env-file .env.dev` (`docs/selfhost.md` + примечание, `README.md`, `AGENTS.md`, комментарий в `docker-compose.yml`); образы собраны со свежего клона (api/worker/web/browser); acceptance «Self-host-установка» закрыто

## Цель

Превратить продукт в бизнес: тарифы и биллинг, open-core упаковка для self-host,
мониторинг, масштабирование, плагинная фреймворк для сторонних адаптеров.

## Задачи

### 1. Тарифы и биллинг
- [x] Тарифы: Trial (1 резюме, 1 день) / Pro (10 резюме, безлимит)
- [x] Система баланса на токены llm, если использовать дефолтную модель через сайт (инкремент 2)
- [x] Топ-апы токенов: каталог пакетов, платёж, webhook `token_topup`, идемпотентность (инкремент 3)
- [x] Биллинг: ЮKassa; подписка, чеки (подписка + платёж + webhook + фискальные чеки 54-ФЗ готовы)
- [x] Метринг использования: циклы, LLM-токены, отклики; лимиты по тарифу
- [x] Ценообразование — закрыто (инкремент 12): решение `product_plan.md` §5.6 (Pro 990 ₽/мес, только месячная; Trial бесплатно; топ-апы 290/990/3490 ₽)

### 2. Open-core / self-hosted
- [x] docker-compose для self-host: Postgres + API + web + browser pool (+ noVNC) — `docker-compose.yml` (postgres, redis, api, web, browser: Xvfb+noVNC+CDP)
- [x] Конфиг (.env), доки установки, обновления — `.env.selfhost.example` + `docs/selfhost.md` (установка, быстрый старт, LLM, отличия от SaaS)
- [x] Разделение лицензий: ядро (core, API, ЛК, browser pool) — MIT; SaaS-надстройки (биллинг) — проприетарные — `LICENSE` (MIT) + маркеры «SaaS-надстройка (open-core)» в billing-файлах
- [x] Мульти-тенантная модель одна: single-user = один user_id — `SqlStorage` изолирован по `user_id`; self-host = один пользователь
- [x] Флаг `BILLING_ENABLED` (self-host): безлимит (обход лимитов через `limits.py`), шлюз выключен (503 на платежи/webhook), синтетическая pro-подписка, фронтенд «Self-host»

### 3. Мониторинг и алерты
- [x] Частота капч, ошибки hh.ru/habr/getmatch, здоровье пула браузеров — `system_events` + `MetricsStore` (captcha/source_error/job_done/job_failed), `/monitoring/status` (БД, CDP, пул)
- [x] Алерты (telegram/email), статус-страницы — `AlertService` (пороги + кулдаун, каналы telegram/email) + публичная `/status` (автообновление 30 c)

### 4. Масштабирование и надёжность
- [x] Горизонтальные воркеры (очередь Redis, SSE через pub/sub) (инкремент 9) — `RUNNER_MODE=process|celery`; общая логика `runner.py::execute_job` (in-process + Celery-задача `tasks.py::run_job`, broker=Redis); `events_bus.py` (NullBus/RedisEventBus, канал `job_events`, nudge-паттерн: Postgres — источник истины, pub/sub будит SSE, сбой шины → fallback в опрос БД); compose-сервис `worker` (`CELERY_WORKER=1`, стартует после healthy api); `tests/test_worker.py` (14 тестов)
- [x] Бэкапы, DR, восстановление (инкремент 8) — `core/backup.py` + `infra/scripts/backup.py` (Postgres `pg_dump -Fc` + профиль браузера tar.gz, manifest/sha256, `--keep`, restore с верификацией; восстановление проверено тестами)
- [x] 152-ФЗ: хостинг в РФ (доки, ст. 18), согласие (ст. 9, фиксация даты/версии), удаление данных по запросу (ст. 21, `DELETE /auth/account`) (инкремент 11)

### 5. Плагинная фреймворк
- [x] Публичные доки для сторонних JobSource-адаптеров — `docs/adapters.md` (контракт JobSource, схема данных, регистрация, версионирование, антибот, ошибки, тесты, ToS)
- [x] Реестр адаптеров, версионирование — `core/sources/registry.py` (реестр + `SOURCE_API_VERSION`/`SUPPORTED_API_VERSIONS`, саморегистрация `@register_source`, `get_source`/`list_sources`, `SourceVersionError`)

## Критерии приёмки
- [x] Пользователь может оформить подписку и оплатить; лимиты по тарифу работают — `tests/test_billing_api.py` (подписка `test_subscribe_creates_payment`, оплата через webhook `test_webhook_valid_signature_activates_pro`, enforcement `test_saas_limits_enforced_when_billing_enabled` + `test_start_job/apply/create_resume_billing_required`)
- [x] Self-host-установка с чистого сервера < 1 часа — проверено симуляцией на свежем клоне (инкремент 15): bootstrap (`.env.selfhost.example` → `.env.dev` + `gen_secrets.py`, каталоги браузера uid 1000), `docker compose --env-file .env.dev config` (валиден, секреты/порты резолвятся), сборка образов api/worker/web/browser; найден и исправлен разрыв интерполяции env (доки — `--env-file .env.dev`); остаток: финальный ручной прогон на реальном чистом сервере (недоступен в этой среде)
- [x] Мониторинг: частота капч/ошибки пула видны (`/status`, `/monitoring/*`), алерты срабатывают (тесты AlertService)
- [x] Восстановление из бэкапа проверено — `tests/test_backup.py::test_postgres_backup_restore_roundtrip` (dump → DROP DATABASE → restore → проверка строк)
- [x] Горизонтальные воркеры: `RUNNER_MODE=celery` — джобы исполняет отдельный worker (очередь Redis), SSE получает события через pub/sub (nudge) с fallback в опрос БД, double-execution исключён (conditional UPDATE) — `tests/test_worker.py`

## Риски и заметки
- Биллинг: RU (ЮKassa), только РФ.
- 152-ФЗ: персональные данные (резюме, опыт) — хостинг в РФ.
