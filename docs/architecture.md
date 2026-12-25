# Архитектура ai-job-hunter (SaaS)

Документ фиксирует решения генплана (`plans/product_plan.md`) и их обоснование.
Обновляется по мере реализации этапов.

## 1. Платформа деплоя: compose + ssh (не k8s)

**Решение:** один сервер, `docker compose` (5 сервисов), деплой по SSH из GitHub Actions.

Обоснование:
- Продукт — self-hosted open-core: пользователь должен разворачивать то же самое
  одной командой (`docker compose up`). K8s-манифесты для одного сервера — избыточны.
- Браузерный сервис (Chromium CDP) — stateful, с bind-mount профиля; в k8s это
  PV + hostNetwork-акробатика. На одном сервере — просто bind-mount.
- Мульти-тенантность на уровне БД (tenant_id) — без горизонтального шардинга
  инфраструктура не нужна.

Точки роста (когда упрёмся):
- api stateless (сессии в Redis, секреты в БД) → горизонтальный масштаб api за LB;
- browser — пул контейнеров (по 1 Chromium) с очередью задач в Redis (этап 9);
- postgres — репликация/бэкапы (pgBackRest/WAL-G) при росте данных.

## 2. Слои и границы

```
core/        — доменное ядро: модели, storage, pipeline, LLM-клиент, sources.
               НЕ зависит от fastapi/uvicorn (проверяется import-linter).
backend/     — HTTP-слой: FastAPI app, API routes, auth, job runner
               (in-process; Celery — этап 9), alembic-миграции. Зависит от core.
frontend/    — Next.js 15 (App Router, TypeScript): лэндинг + ЛК.
infra/       — Docker (browser), lint, скрипты (gen_secrets).
scripts/     — legacy-пайплайн (персональный режим). Этап 2: логика
               переезжает в core/, остаются CLI-обёртки.
data/        — персональные данные (CSV) — gitignored. SaaS-данные — в Postgres.
```

Правила:
- `core` не импортирует `backend`, `fastapi`, `celery` (контракт import-linter).
- `backend` не читает `data/*.csv` напрямую — только через core/storage.
- Персональный режим (scripts/) и SaaS-режим (backend) используют один core.

## 3. Сети и порты

| Сервис | Сеть | Порты наружу | Примечание |
|---|---|---|---|
| web | bridge | `${WEB_PORT:-3000}` | Next.js standalone, non-root |
| api | **host** | `${API_PORT:-8000}` | host-сеть: ходит в pg/redis через localhost |
| postgres | bridge | `127.0.0.1:${POSTGRES_PORT:-5432}` | только loopback |
| redis | bridge | `127.0.0.1:${REDIS_PORT:-6379}` | только loopback |
| browser | **host** | 9222 (CDP), 5901 (VNC) | Chrome 136+ биндит CDP только на loopback, `--remote-debugging-address` игнорируется → host-сеть обязательна |

- web (bridge) обращается к api через `host.docker.internal` (extra_hosts: host-gateway).
- `NEXT_PUBLIC_API_URL` — bake-ится в фронтенд при сборке (build-arg).
- Конфликты портов на хосте решаются через env-файлы (см. ниже), compose-файл
  не меняется.
- api (host-сеть) слушает на всех интерфейтах хоста (web должен его видеть через
  host-gateway). В prod — закрыть наружу файрволом/реверс-прокси (наружу только
  web :3000 и vnc :5901 в dev).

## 4. Env-файлы

| Файл | В git | Назначение |
|---|---|---|
| `.env.example` | да | шаблон всех переменных + документация |
| `.env.dev` | нет | локальная разработка (на этом хосте: 3001/8001/5433) |
| `.env.test` | нет | CI (фиктивные секреты) |
| `.env.prod` | нет | продакшен (секреты — `gen_secrets.py`) |

Compose читает `${ENV_FILE:-.env.dev}` (`required: false`). Секреты:
`python3 infra/scripts/gen_secrets.py --file .env.prod` (JWT_SECRET, FERNET_KEY,
POSTGRES_PASSWORD). В prod пустые `JWT_SECRET`/`FERNET_KEY` → fail-fast при старте
(`backend/app/config.py`).

## 5. Образы и реестр

- Локально: `ai-job-hunter-api:local`, `ai-job-hunter-web:local`,
  `hh-playwright-browser:local` (build из compose).
- CI/деплой: GHCR `ghcr.io/<owner>/ai-job-hunter-{api,web,browser}:<tag>`;
  теги — `latest` + commit/tag. Переменные `API_IMAGE`/`WEB_IMAGE`/`BROWSER_IMAGE`
  подставляются на сервере при деплое.
- Браузерный образ — `mcr.microsoft.com/playwright:v1.64.1-noble` (Xvfb :99,
  x11vnc :5901, Chromium CDP :9222, профиль `/home/pwuser/pw-profile`).

## 6. Данные

- **SaaS:** Postgres 16 (SQLAlchemy + Alembic), Redis 7 (сессии, очереди Celery,
  кэш). Схему ведут миграции (`backend/alembic/`), базовая — `meta` (key-value,
  `schema_version`).
- **Персональный режим:** CSV в `data/` (storage.py, атомарная запись). Этап 2 —
  миграция CSV→SQL (скрипт + обратный экспорт), после чего `data/` остаётся
  только для legacy-совместимости.
- Секреты пользователей (LLM API keys, cookies hh.ru) — Fernet-шифрование,
  ключ — `FERNET_KEY`.

## 7. Мульти-сурсность (этап 7)

`core/sources/` — интерфейс `Source` (search/fetch_details/apply/extract_negotiations)
+ реализация `hh` (перенос логики fetch_hh/cdp_actions). Новые источники —
plug-in без изменения ядра.

## 8. Миграция с текущего окружения

1. Остановить старый контейнер `hh-browser` (image `hh-playwright-browser:local`).
2. `docker compose up -d browser` — новый сервис с тем же образом, теми же
   mounts (профиль `~/.pw-mcp-profile`, VNC-passwd `~/.vnc/passwd`).
3. Проверить: `curl http://localhost:9222/json/version`, VNC :5901.
4. Личный пайплайн (`scripts/`) продолжает работать без изменений (CDP :9222).

## 9. Job runner (фоновые циклы)

**Решение:** цикл выполняется in-process внутри процесса api (`JobRunner`,
`backend/app/runner.py`) — `ThreadPoolExecutor` с одним воркером. Состояние
машины и прогресс живут в Postgres (`jobs`, `job_events`), а не в памяти
процесса.

Обоснование:
- «Пока один воркер» — один сервер, один процесс api; отдельный Celery-worker
  — избыточное сложение на этом этапе.
- Тестируемость: `JobRunner(engine, cycle_fn=mock)` инжектится в `create_app` —
  тесты не поднимают брокер.
- SSE-прогресс читается из Postgres (`job_events`), а не из памяти процесса:
  reconnect по `Last-Event-ID` работает, состояние раннера восстановимо.
- Без новых зависимостей (Celery/Redis-брокер) в базовом образе.

Инварианты:
- Один активный цикл на пользователя (`pending`/`running`) — повторный
  `POST /jobs` → 409.
- `CaptchaError` → статус `needs_captcha` (глобальный стоп, ручное решение
  через VNC); прочие `SourceError`/исключения → `failed` с retry
  (`attempt < max_attempts`).
- Apply внутри цикла не делается — отклики отдельный явный API (этап 3, Task 4).

Точка роста (этап 9) — реализована в инкременте 9: вынос раннера в
Celery-worker + очередь/pub-sub Redis для горизонтального масштабирования
(§14); схема `jobs`/`job_events` и SSE-контракт не меняются.

## 10. Что НЕ делаем (осознанно)

- Не делаем k8s, не делаем микросервисы (монолит api + worker-процессы).
- Не делаем отдельный BFF — Next.js ходит в API напрямую (CORS).
- Не делаем OAuth-провайдеров в этапе 1 — email+password (argon2) + JWT.
- Не фильтруем вакансии по вилке (правило процесса: сигнал вилки — из приглашений).

## 11. Браузерный пул (этап 4)

**Решение:** один Chromium (существующий browser-сервис, CDP :9222) + N
изолированных Playwright-контекстов на пользователя — НЕ браузер на
пользователя. `core/browser/pool.py` (`BrowserPool`), режим включается
`BROWSER_POOL_ENABLED` (по умолчанию выключен; flow «подключить hh.ru» и
noVNC-sidecar готовы — см. ниже).

Обоснование:
- RAM-бюджет: контекст ≈ 50–150 МБ против ~500 МБ+ на Chromium-процесс.
  16 активных контекстов — приемлемо; 16 браузеров — нет.
- **Контексты НЕ переживают отключение CDP-сессии** (проверено эмпирически:
  после `browser.close()` от `connect_over_cdp` остаётся только дефолтный
  контекст браузера). Поэтому пул держит состояние **на диске**, а не в
  живых контекстах: storage_state на пользователя — единственный источник
  правды о сессии.
- Loop-независимость: async-объекты Playwright привязаны к event-loop, а
  каждая мутация HHSource выполняется в своём `asyncio.run()` (новый loop,
  разные потоки: job-worker / threadpool FastAPI). Поэтому каждая операция
  пула открывает собственную `connect_over_cdp`-сессию и закрывает её после
  завершения; `browser.close()` при CDP-подключении — только отключение,
  браузер не убивается.

Модель «storage_state на операцию»: `with_context(user_id, fn)` → своя
CDP-сессия → свежий контекст, загруженный из `state_{user_id}.json` →
`fn(ctx)` → обновлённый storage_state обратно на диск → закрытие контекста и
сессии. Изоляция юзеров — раздельные state-файлы; дефолтный контекст
(legacy-пайплайн) не трогается, т.к. пул всегда создаёт свежие контексты.

Файлы состояния (на диске, `BROWSER_STATE_DIR`):
- `state_{user_id}.json` — storage_state (cookies + localStorage):
  переживает перезапуск пула и eviction; загружается при каждой операции;
- `registry.json` — `{user_id: {last_used, busy, busy_since}}` (wall-clock;
  busy старше 30 мин считается протухшим — краш-рекавери).

Конкурентность: per-user busy-флаг не даёт параллельным мутациям одного
юзера затереть чужое состояние; `max_active` — лимит параллельных операций
(нагрузка на браузер), превышение → `SourceError` (пул исчерпан).
Eviction: `evict_idle()` удаляет state-файлы idle-юзеров (не busy, старше
`idle_timeout`).

noVNC/капча («sidecar»-модель, tasks 2–3): пул-Chromium остаётся headless;
видимый sidecar на пользователя поднимается по требованию:
`core/browser/sidecar.py` (`SidecarManager`) — Xvfb `:100+слот` + x11vnc
`:6000+слот` + отдельный Chromium (CDP `:9300+слот`, user-data-dir из
`SIDECAR_BASE_DIR`) + websockify/noVNC `:9400+слот`. Управление — control
service в browser-контейнере (`infra/docker/browser/control_service.py`,
порт 9230, host-сеть; stdlib HTTP, опциональный токен `X-Control-Token`).
Бэкенд-гейтвей `backend/app/sidecar_gateway.py` + эндпоинты `/hh/sidecar*`
(auth, только владелец; доступны только в pool-режиме, иначе 409):
- `POST /hh/sidecar` — старт (идемпотентен); если у юзера есть storage_state
  в пуле — вливается в sidecar (та же сессия: логин или решение капчи);
  ответ — `novnc_url` + `vnc_password`;
- `POST /hh/sidecar/sync` — экспорт storage_state из sidecar в пул
  (`BrowserPool.store_state`) + эвристика `hh_session` (cookies домена hh.ru);
- `DELETE /hh/sidecar` — стоп; `GET /hh/sidecar` — статус (без пароля).

Флоу: «подключить hh.ru» — старт sidecar → логин через noVNC → sync;
капча — job `needs_captcha` → старт sidecar (инъекция state пула) →
решение через noVNC → sync → `POST /jobs/{id}/retry`. Ограничение ~4
одновременных sidecar'ов (лимит control service → 503).

Точка роста (этап 9): пул контейнеров (по 1 Chromium) с очередью задач в
Redis — интерфейс `BrowserPool` (`with_context`/`store_state`/`evict_idle`)
не меняется, меняется только транспорт (CDP-URL на контейнер).

## 12. Мониторинг и алерты (этап 9)

**Решение:** события фиксируются в Postgres (`system_events`), агрегация —
`core/metrics.py` (`MetricsStore`), алерты — `backend/app/alerting.py`
(`AlertService`), статус — публичный роутер `/monitoring/*` + страница `/status`.

Обоснование:
- События в БД (а не в памяти): переживают перезапуск api, дают историю и
  агрегацию за окно; источник правды — тот же Postgres, что и jobs.
- `MetricsStore` в `core` (без fastapi): переиспользуем в self-host и в
  legacy-режиме; контракт import-linter соблюдён.
- Захуки в `JobRunner._run` (`_record`): сбой записи метрики/алерта НЕ влияет
  на выполнение джоба (try/except вокруг `_record`).
- Алерты: пороги по типу события (captcha / source_error) за окно + кулдаун
  (in-memory, сбрасывается при рестарте). Каналы — инжектируемые senders
  (telegram/email); сбой канала не роняет сервис.
- Статус-эндпоинты публичные (без авторизации): `/monitoring/status`
  (БД, CDP, пул, alerts_enabled, uptime), `/monitoring/metrics?window_minutes`,
  `/monitoring/events?limit`. Страница `/status` — client component,
  автообновление 30 c.

События (`event_type`): `captcha`, `source_error`, `job_done`, `job_failed`,
`alert_sent`. `source` — источник (hh/habr/getmatch/unknown), извлекается из
текста ошибки (`source_from_error`). Точка роста: вынос агрегации в отдельный
процесс/материализованные представления при росте объёма событий.

## 13. Бэкапы и DR (этап 9)

**Решение:** логика бэкапа/восстановления — `core/backup.py` (чистая, без
fastapi), CLI — `infra/scripts/backup.py` (`backup`/`restore`/`verify`).
Компоненты: Postgres (`pg_dump -Fc`) и профиль браузера (tar.gz
`~/.pw-mcp-profile`). Каталог бэкапа:
`backup-YYYYmmdd-HHMMSS/{postgres.dump, browser.tar.gz, manifest.json}`
(0700/0600 — содержит персональные данные).

Обоснование:
- `core/backup.py` типизирована и тестируема: manifest (sha256/size на
  компонент), верификация перед восстановлением, `prune_old` (keep N),
  атомарный `create_backup` (частичный каталог удаляется при сбое).
- Два режима инструментов Postgres: direct (бинарники в PATH, пароль через
  `PGPASSWORD`) и docker (`docker exec -i <container>`; внутри контейнера
  сервер всегда `localhost:5432`) — работает и на хосте без `pg_dump`, и в CI
  (ubuntu-latest имеет `pg_dump`).
- `restore_postgres`: создание БД при отсутствии + `pg_restore --clean
  --if-exists`; exit 1 без `ERROR:` в stderr терпим (предупреждения).
- Redis не бэкапится (без персистентных данных); `.env`/секреты не входят в
  бэкап (управляются отдельно, `gen_secrets.py`).
- Восстановление проверено интеграционным тестом (`tests/test_backup.py`):
  временная БД → таблица+строки → dump → `DROP DATABASE` → restore → проверка
  строк (direct-режим в CI, docker-режим локально, skip если ни того, ни
  другого).

## 14. Горизонтальные воркеры (этап 9, инкремент 9)

**Решение:** исполнение джобов вынесено из процесса api в Celery-воркеры
(`RUNNER_MODE=celery`; дефолт — `process`, как раньше). Общая логика
исполнения — `backend/app/runner.py::execute_job(engine, job_id, ...)` —
вызывается и из in-process раннера (`JobRunner._run`), и из Celery-задачи
(`backend/app/tasks.py::run_job`); `JobRunner.submit` в celery-режиме только
диспетчеризует (`run_job.delay(job_id)`), исполнять джоб не берётся. Очередь
— Redis (`broker=settings.redis_url`); воркер — отдельный compose-сервис
`worker` (тот же образ, `CELERY_WORKER=1` → `entrypoint.sh` запускает
`celery worker` без alembic; миграции делает только api, воркер стартует
после healthy api).

Обоснование:
- Postgres — единственный источник истины: переходы статуса — conditional
  UPDATE (`JobStore.transition`, `WHERE id AND status==current`), поэтому
  double-execution при нескольких воркерах исключён: второй воркер не найдёт
  джоб в `pending`. Схема `jobs`/`job_events` и SSE-контракт не меняются
  (точка роста из §9).
- SSE — nudge-паттерн: события пишет исполнитель в `job_events` (Postgres),
  а шина (`backend/app/events_bus.py`, канал `job_events`, payload
  `{"job_id": N}`) только будит SSE-обработчик — SSE перечитывает БД.
  `process` → `NullBus` (SSE опрашивает БД с периодом `_POLL_SECONDS` = 1 c —
  поведение как до инкремента); `celery` → `RedisEventBus` (pub/sub). Сбой
  шины не роняет ни джоб (publish в try/except), ни SSE (fallback в опрос) —
  события не теряются, они в БД.
- publish — sync (redis-py) из исполнителя джоба; subscribe — async
  (redis.asyncio) в SSE-генераторе: фоновый task читает `pubsub.listen()` в
  `asyncio.Queue`, `wait(job_id, timeout)` — `wait_for(queue.get())` с
  фильтрацией по job_id. Таймауты на publish (3 c): сбой Redis не блокирует
  исполнителя джоба.

Известные лимиты:
- «Зависший» `running`: если воркер упадёт посреди джоба, джоб останется
  `running` без исполнителя (stale-job reaper / heartbeat — future work).
- Worker без healthcheck (celery не отдаёт HTTP): наблюдаемость — через
  `/monitoring/*` (события джобов) и логи контейнера.
- В `process`-режиме worker-сервис простаивает (в дефолтном compose всегда
  поднят) — допустимо: ресурсов не потребляет, на процесс не влияет.

## 15. Плагинная фреймворк источников (этап 9, инкремент 10)

**Решение:** источники вакансий регистрируются в реестре
(`core/sources/registry.py`) и инстанцируются через `get_source(name, ...)` —
фабрика больше не хардкодит if/elif по именам. Встроенные адаптеры
(`hh`, `habr`, `getmatch`, `manual`) саморегистрируются декоратором
`@register_source("name")` в модуле класса; `core/sources/__init__.py`
импортирует их (триггер саморегистрации) и ре-экспортирует публичный API
реестра. Сторонний адаптер — класс `JobSource` + `@register_source` (импорт
`from core.sources import register_source`); ядро не правится. Публичные доки
для авторов адаптеров — `docs/adapters.md`.

Версионирование контракта:
- `JobSource.api_version` (атрибут класса, дефолт `"1"`) — версия контракта,
  которую реализует адаптер; `SOURCE_API_VERSION` / `SUPPORTED_API_VERSIONS`
  — версии, которые ядро исполняет.
- Регистрация ленивая: адаптер с любой версией попадает в реестр и виден в
  `list_sources()` (с флагом `supported`). Инстанциация строгая:
  `get_source` для неподдерживаемой версии бросает `SourceVersionError`
  (наследник `SourceError`) — ядро не исполняет неизвестный контракт, но
  discovery его не скрывает.

Обоснование:
- `registry.py` зависит только от `base.py` (без цикла): адаптеры импортируют
  `register_source` из `core.sources.registry`, а не из `core.sources`
  (избегая mid-`__init__` цикла).
- `get_source` ре-экспортируется из реестра, поэтому `core.sources.get_source`
  остаётся monkeypatch-able (call-sites делают ленивый импорт; тесты
  патчат атрибут модуля).
- `list_sources(with_capabilities=True)` читает `capabilities` через
  no-arg-инстанцирование в try/except (сбой конструктора → `None`) — все
  встроенные конструкторы безопасны без аргументов.

Известные лимиты:
- Реестр — процессный (in-memory), глобален на процесс; нет hot-reload
  сторонних плагинов без рестарта (достаточно для SaaS-образа).
- Имя источника нормализуется (`strip().lower()`); коллизии имён — перезапись
  (последний выигрывает).

## 16. Персональные данные и 152-ФЗ (этап 9, инкремент 11)

**Решение:** сервис обрабатывает персональные данные (email, пароль, резюме,
данные о вакансиях) — применяются требования 152-ФЗ. Реализовано:

- **Согласие (ст. 9).** При регистрации пользователь явно отмечает чекбокс
  согласия; `RegisterRequest.consent` (по умолчанию `True` — по ToS §3
  регистрация сама является согласием; явный `consent=false` отклоняется,
  422). Сервис фиксирует `User.consent_at` (UTC) и `User.consent_tos_version`
  (версия условий, `Settings.tos_version`) — аудит «когда и на какую версию
  согласился».
- **Право на удаление (ст. 21).** `DELETE /auth/account` (204) каскадно
  удаляет все данные пользователя: 17 таблиц с колонкой `user_id` + `job_events`
  (через `jobs`), затем строку `users`. Логика — `backend/app/account_service.py`
  (`delete_account_data`); транзакция — commit в teardown `get_session`, откат
  при ошибке. Фронтенд: Настройки → Аккаунт (подтверждение вводом слова).
- **Локализация (ст. 18).** Хранение ПДн граждан РФ — на серверах в РФ. Для
  SaaS это выбор хостинга (облако с регионами в РФ); для self-host —
  ответственность оператора (см. `docs/selfhost.md`). Кодовых изменений нет —
  требование к инфраструктуре/деплою.

Обоснование:
- Согласие дефолт `True`, а не обязательное поле: ToS §3 уже трактует
  регистрацию как согласие; дефолт не ломает существующих API-клиентов и
  тесты, при этом явный отказ (`consent=false`) блокируется.
- Каскадное удаление через Core `delete()` по `user_id` (без ORM-каскадов):
  между core-таблицами и `users` нет FK-ограничений (только `user_id` как
  plain column), поэтому удаление явное и предсказуемое; `job_events` не имеет
  `user_id` — удаляется подвыбором по `jobs`.
