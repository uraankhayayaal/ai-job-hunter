# Self-host (open-core)

ai-job-hunter — open-core: ядро (поиск, отклики, LLM, multi-user, BYO-LLM,
мульти-сурсность) свободно (MIT). Монетизация (тарифы trial/pro, платёжный
шлюз ЮKassa, фискальные чеки 54-ФЗ) — SaaS-надстройка, которую можно
**выключить** для self-host: владелец системы безлимитен.

## Что такое self-host-режим

Один флаг — `BILLING_ENABLED=false`:

- **Безлимит**: тарифные лимиты (trial: 1 резюме / 1 день; pro: 10 резюме)
  не применяются — можно создавать сколько угодно резюме, запускать циклы и
  откликаться.
- **Платёжный шлюз не используется**: Yookassa-ключи не нужны.
- **Эндпоинты `/billing/*`** отвечают синтетической pro-подпиской
  (`max_resumes=null` = безлимит) и `503` на платежи/webhook.
- **Фронтенд** показывает бейдж «Self-host» и «резюме: N/∞», без кнопки
  покупки и без секции топ-апов.
- Остальной функционал (multi-user, BYO-LLM, мульти-сурсность, браузерный
  пул) — как в SaaS.

SaaS-режим (дефолт) — `BILLING_ENABLED=true`: тарифы и оплата включены.

## Установка

Требования — как в [README](../README.md): Docker + Compose, Python 3.12+,
Node.js 22+, аккаунт hh.ru.

1. **Клонируйте репозиторий**
   ```bash
   git clone <repo-url> && cd ai-job-hunter
   ```
2. **Создайте env-файл** из self-host-шаблона (биллинг уже выключен):
   ```bash
   cp .env.selfhost.example .env.dev
   python3 infra/scripts/gen_secrets.py --file .env.dev
   ```
   При конфликте портов на хосте поменяйте `WEB_PORT`/`API_PORT`/`POSTGRES_PORT`.
3. **Поднимите стек** (все команды `docker compose` используют `--env-file .env.dev` —
     почему — в примечании ниже):
    ```bash
    docker compose --env-file .env.dev up -d
    ```
     Сервисы: `web` (:3000), `api` (:8000), `worker` (Celery-воркеры джобов),
     `postgres`, `redis`, `browser` (Xvfb `:99` + x11vnc `:5901` + Chromium с
     CDP `:9222`). Проверка: `docker compose --env-file .env.dev ps` (healthy),
     `curl localhost:8000/healthz`. Режим исполнения джобов — `RUNNER_MODE`
     в `.env.dev`: `process` (дефолт, джобы исполняет api, worker простаивает)
     или `celery` (горизонтальные воркеры, очередь Redis; см.
     `docs/architecture.md` §14).

    > **Почему `--env-file .env.dev`:** интерполяция compose (`${VAR:-}` в блоках
    > `environment:`, `ports:`, `volumes:`) читает переменные shell и файл `.env`,
    > но **не** цель `env_file`. Без флага `JWT_SECRET`/`FERNET_KEY` будут пустыми,
    > порты и `POSTGRES_PASSWORD` — значениями по умолчанию, пути профиля браузера —
    > `/home/ayaal/...`.
4. **Настройте Playwright MCP**: подключите к браузеру через
   `--cdp-endpoint http://localhost:9222` (не запускает свой; логин hh.ru
   сохраняется в профиле между сессиями).
5. **Залогиньтесь в hh.ru** в профиле браузера (через агента или вручную).
6. **Создайте персональные файлы** — попросите агента выполнить скилл
   `hh-init`: создаст `data/PROFILE.md`, `data/*.csv`, `data/*.md` из шаблонов.
7. **Заполните `data/PROFILE.md`** — текущая работа, цели, ограничения,
   резюме (R1/R2), исключённые компании.

### Подготовка каталогов браузера (clean server)

browser-сервис работает от uid 1000 и bind-монтирует каталоги хоста. Перед
первым `docker compose up` создайте каталог профиля Chromium и передайте его
в uid 1000 (иначе контейнер не сможет писать в профиль):

```bash
mkdir -p ~/.pw-mcp-profile
chown 1000:1000 ~/.pw-mcp-profile   # если ваш пользователь не uid 1000 — через sudo
```

Опционально (без них браузер поднимется, но x11vnc будет без пароля, а
per-user sidecar-браузеры — отключены):

```bash
mkdir -p ~/.vnc && echo "vnc-pass" > ~/.vnc/passwd && chown 1000:1000 ~/.vnc/passwd
mkdir -p ~/.hh-saas/sidecars && chown 1000:1000 ~/.hh-saas/sidecars
```

В `.env.dev` укажите абсолютные пути (в шаблоне по умолчанию `/home/ayaal/...` —
замените на свой; `$HOME` в env-файле не раскрывается, нужен абсолютный путь):

```
BROWSER_PROFILE_DIR=/home/<user>/.pw-mcp-profile
VNC_PASSWD_FILE=/home/<user>/.vnc/passwd
SIDECAR_BASE_DIR=/home/<user>/.hh-saas/sidecars
```

Если ваш пользователь не uid 1000: либо создайте пользователя с uid 1000,
либо поменяйте `user: "1000:1000"` (сервис `browser` в `docker-compose.yml`)
на свой uid и передайте каталоги в этот uid.

## Быстрый старт

- **Первый запуск:** «выполни `hh-init`».
- **Запуск цикла:** «запусти цикл» — агент прочитает `docs/process.md` и
  выполнит шаги по порядку.

## LLM

BYO-LLM: пользователь задаёт свой провайдер/модель/ключ через ЛК
(`PUT /settings/llm`), ключ шифруется Fernet. Без доступной модели цикл
работает в детерминированном режиме (без LLM-классификации).

В self-host-режиме токены LLM не ограничены балансом (безлимит); дневной
лимит `LLM_DAILY_TOKEN_LIMIT` (0 = без лимита) действует как защита от
случайного расхода.

## Мониторинг и алерты

Доступно в обоих режимах (SaaS и self-host):

- **Статус-страница** `/status` (публичная, без авторизации): здоровье БД,
  браузера CDP и пула, метрики за окно, последние события. Автообновление 30 c.
- **API** (публичные): `GET /monitoring/status`, `GET /monitoring/metrics?window_minutes=60`,
  `GET /monitoring/events?limit=50`.
- **События**: частота капч, ошибки источников (hh/habr/getmatch), завершение/сбой
  циклов — в таблице `system_events`.
- **Алерты** (опционально): пороги по капчам/ошибкам за окно + кулдаун; каналы
  Telegram и/или email. Включается `ALERTS_ENABLED=true` + заполнение
  `ALERTS_TELEGRAM_*` и/или `ALERTS_SMTP_*` (см. `.env.selfhost.example`).
  Тот же SMTP (`ALERTS_SMTP_*`) используется для писем восстановления пароля
  (`PASSWORD_RESET_TTL_MINUTES`, `FRONTEND_BASE_URL`).

## Бэкапы и восстановление (DR)

В бэкап входит (содержит персональные данные):

- **Postgres** — `pg_dump -Fc` всей базы (пользователи, резюме, jobs, биллинг, события);
- **профиль браузера** — `~/.pw-mcp-profile` (сессия hh.ru, cookie) как `browser.tar.gz`.

Не входит: Redis (без персистентных данных — только будущие rate-limit счётчики),
`.env`/секреты (управляются отдельно — `infra/scripts/gen_secrets.py`).

### Создание бэкапа

```bash
python3 infra/scripts/backup.py backup --out /var/backups/hh --keep 7
```

- Каталог: `/var/backups/hh/backup-YYYYmmdd-HHMMSS/{postgres.dump, browser.tar.gz, manifest.json}`;
  права 0700/0600.
- `--keep 7` — хранить последние 7 бэкапов (старые удаляются).
- Режим Postgres: если `pg_dump` на хосте — direct; иначе `docker exec` внутри
  контейнера `ai-job-hunter-postgres-1` (переопределяется `BACKUP_PG_CONTAINER`).
- Env: `POSTGRES_HOST/PORT/USER/PASSWORD/DB`, `BROWSER_PROFILE_DIR`
  (по умолчанию `~/.pw-mcp-profile`).

Cron (ежедневно в 03:00, хранение 7 дней):

```cron
0 3 * * * cd /path/to/ai-job-hunter && python3 infra/scripts/backup.py backup --out /var/backups/hh --keep 7 >> /var/log/hh-backup.log 2>&1
```

### Проверка целостности

```bash
python3 infra/scripts/backup.py verify --from /var/backups/hh/backup-YYYYmmdd-HHMMSS
```

(manifest + размер + sha256 каждого компонента; exit 1 = повреждён).

### Восстановление

1. Остановите стек: `docker compose --env-file .env.dev down` (api/browser не должны писать в БД/профиль).
2. Восстановите базу:
   ```bash
   python3 infra/scripts/backup.py restore --from /var/backups/hh/backup-... --components postgres
   ```
   (БД создаётся при отсутствии; `pg_restore --clean --if-exists`).
3. При необходимости — профиль браузера:
   ```bash
   python3 infra/scripts/backup.py restore --from /var/backups/hh/backup-... --components browser
   ```
4. Поднимите стек: `docker compose --env-file .env.dev up -d`.

Перед восстановлением проверьте бэкап через `verify`. Компоненты восстанавливаются
выборочно (`--components postgres,browser`); по умолчанию — все из manifest.

## Отличия от SaaS

| | SaaS (`BILLING_ENABLED=true`) | Self-host (`BILLING_ENABLED=false`) |
|---|---|---|
| Тарифы | trial / pro | нет (безлимит) |
| Лимит резюме | 1 (trial) / 10 (pro) | безлимит |
| Платёжный шлюз | ЮKassa | не используется |
| Фискальные чеки | 54-ФЗ | не формируются |
| `/billing/subscribe` | платёж | 503 |
| `/billing/subscription` | реальная подписка | синтетическая pro (безлимит) |

## Лицензия

Ядро — [MIT](../LICENSE). SaaS-надстройки биллинга помечены в файлах
комментарием «SaaS-надстройка (open-core)» и не требуются для self-host.
