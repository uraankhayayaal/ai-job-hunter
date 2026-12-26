# AGENTS.md — инструкция для ИИ-агентов

Рабочая инструкция для ИИ-агентов (opencode / Codex / Claude Code), работающих в этом репозитории. Человек-ориентированное описание проекта (зачем, установка, быстрый старт) — в `README.md`.

## Проект
Автоматизация поиска работы на hh.ru через ИИ-агента: непрерывный поиск релевантных вакансий, выборочные отклики, итеративное улучшение резюме по метрикам (просмотры, приглашения). Долгоиграющий процесс: каждый цикл фиксируется в журналах, следующий цикл (и ИИ) видят историю.

Параллельно ведётся превращение личного пайплайна в SaaS (лэндинг + личный кабинет + multi-user + BYO-LLM + мульти-сурсность): генплан — `plans/product_plan.md`, этапы — `plans/stages/01…09-*.md` (статусы обновлять по мере выполнения), архитектурные решения — `docs/architecture.md`.

## Точка входа
- **Первый запуск** (нет персональных файлов `data/PROFILE.md`, `data/*.csv`, `data/*.md`): скилл **`hh-init`** — создать их из шаблонов `*.example.*` и заполнить.
- **Запуск цикла:** читать **`docs/process.md`** — порядок шагов (1 → 2 → отклики по сигналу → 3 → 4) и ссылки на процессные скиллы.
- **SaaS-разработка:** текущий этап — `plans/stages/NN-*.md` (статус «в работе»/«готово» + критерии приёмки), решения — `docs/architecture.md`; слои: `core/` (ядро, без fastapi), `backend/` (FastAPI + Alembic + Celery), `frontend/` (Next.js), `infra/` (Docker/скрипты), `scripts/` (legacy-пайплайн, не ломать).
- **Скиллы** (рабочие инструкции по шагам, `.agents/skills/`):
  - `hh-check-applications` — шаг 1: проверка откликов (приглашения/ответы)
  - `hh-vacancy-search` — шаг 2: поиск и исследование вакансий, топ-10
  - `hh-apply` — проведение откликов по сигналу
  - `hh-resume-edit` — шаг 3: анализ и правка резюме
  - `hh-cycle-report` — шаг 4: итоги цикла, журналы, статистика
  - `hh-init` — инициализация (первый запуск)
  - `hh-infra` — инфраструктура (браузер CDP :9222, Xvfb :99, x11vnc, Remmina)

## Правила Bash
Жёсткие правила вызовов bash (локальная модель часто натыкается на отказы пермишенов):
- **Запрещено `rg`** — только `grep` или Python-скрипты.
- **Запрещено `python3 -c`** — разрешён только запуск файлов: `python3 scripts/<name>.py ...`.
- **Запрещено объединять команды** через `;`, `&&`, `||` или пайпы `|` в одном вызове bash — один вызов bash = одна простая команда.
- **Проверка состояния базы и топ-10** — всегда `python3 scripts/status.py --json` вместо ручного grep/wc по CSV.

## Субагенты и slash-команды
**Субагенты** (`.opencode/agents/`, запускает оркестратор):
- `@hh-scraper` — батчевый парсинг вакансий hh.ru (шаг 2): открывает страницы в своём контексте, извлекает детали (вилка, 3 слоя требований, формат) и возвращает агрегированный JSON. Стоп-правила: ≤2 попытки на закрытие модалки/пагинации; капча → стоп батча + сохранение прогресса + запрос ручного ввода (Xvfb/VNC); закрытие вкладок Playwright после каждой пачки. Поиск: после каждой страницы — `scripts/known_check.py --file` (exit 10 → стоп пагинации). Фолбэк для детерминированного HTTP-пути (`scripts/fetch_hh.py`) при капче/ошибках.
- `@resume-critic` — read-only независимое ревью резюме hh.ru (шаг 3): критика предложенной версии по требованиям вакансий перед фиксацией новой версии.

**Slash-команды** (`.opencode/commands/`, opencode):
- `/hh-init` — инициализация (первый запуск): персональные файлы из шаблонов + генерация `data/state.json` и `data/golden_vacancies.json`.
- `/hh-cycle` — полный недельный цикл по `docs/process.md` с батчевым делегированием парсинга в `@hh-scraper`.
- `/hh-check` — шаг 1: проверка откликов (приглашения/ответы).
- `/hh-apply` — проведение откликов по сигналу (обязательный `scripts/guard_check.py` перед откликом).

**`data/state.json`** — реестр уже обработанных URL/ID вакансий для инкрементального обхода:
- Структура: `{version, updated, processed: {R1: [id...], R2: [id...]}}`.
- `@hh-scraper` читает его перед поиском и пропускает уже обработанные ID (обходит только новые вакансии).
- Обновляется после каждой успешной пачки (добавить обработанные ID + `updated`).
- Персональный (в `.gitignore`); создаётся из `data/state.example.json` при `hh-init`; не редактировать вручную вне процесса.

## Недельный цикл
| Фаза | Когда | Что делать |
|---|---|---|
| 1. Редактирование | начало цикла | Обновить резюме (описание, навыки, вилка) по итогам анализа прошлого цикла; каждое изменение — в `data/resumes.md` (что, зачем/гипотеза) |
| 2. Отклики | 1 неделя | Выборочные отклики на релевантные вакансии (приоритет — Go / AI-агенты); не «забивать» все вакансии сразу; каждый отклик — в `data/applications.csv` (строка с соответствующим `резюме`; гипотеза, кастомизация) |
| 3. Подведение итогов | конец цикла | Показатели (просмотры, приглашения, ответы); заполнить «Влияние» в `data/resumes.md` (метрики до → после); обновить исходы откликов в `data/applications.csv`; анализ вакансий по релевантности; обновление `data/vacancies.csv` + `data/vacancies_research.csv`; статистика `python3 scripts/stats.py` → `data/stats.md`; сводка требований `scripts/analyze_requirements.py` → сообщить пользователю; задать пользователю вопросы о навыках |
| 4. Новый цикл | — | Повтор с фазы 1 |

## Критичные правила
- **Делегирование тяжёлого парсинга:** основной агент **не читает десятки страниц hh.ru напрямую в своём контексте** — батчевый поиск вакансий (шаг 2) делегируется сабагенту `@hh-scraper` (пачки по `research.batch_size` из `config.json`), а независимое ревью резюме (шаг 3) — сабагенту `@resume-critic`. Оркестратор работает только с агрегированными JSON-сводками (`--json`).
- **Детерминированный пайплайн (основной путь):** шаг 1 — `scripts/extract_negotiations.js` → `scripts/sync_negotiations.py` (статусы откликов, forward-only по рангам из `storage.py`); шаг 2 — `scripts/pipeline.py` (триаж + пул + очередь) → `scripts/fetch_hh.py` (детали через HTTP, конкурентно asyncio/httpx, без браузера; капча → exit 2) → классификация LLM → `scripts/apply_triage.py --classified` (research); отклик — `scripts/cdp_actions.py apply` (CDP :9222: guard → клик → запись в CSV; капча → exit 2). Браузер и `@hh-scraper` — фолбэк при капче и ошибках HTTP.
- **Осторожные и выборочные отклики:** вакансий не так много — откликаться только на релевантные, не всё подряд.
- **Повторный отклик — только спустя 1 месяц** (дата фиксируется в поле `повтор_не_ранее` в CSV).
- **Исключённые компании (из профиля):** перед выбором на отклик и перед самим откликом сверять компанию со списком «Исключённые компании» в `data/PROFILE.md` — не открывать, не откликаться; резюме скрыты от них.
- **После каждого анализа** — сообщить пользователю краткую сводку требований к кандидатам и дополнительно спросить о его навыках.
- **Не фильтровать по вилке:** компании с высокой вилкой обычно не указывают её. Вилку в CSV записываем как есть («не указана» — нормально), а сигнал реальной вилки берём из **приглашений**: каждое приглашение от отклика фиксируем в CSV (`статус=приглашение`) и подмечаем в `data/cycles.md` — приглашение от компании без указанной вилки = вероятная высокая вилка.
- **Правки резюме** — только после одобрения пользователя; авто-репост при любом редактировании; кулдаун ручных поднятий — 7 ч; React-поля — нативный setter.
- **Персональные данные** — только в `data/` (в `.gitignore`); не выводить наружу, не коммитить.

## Контракты данных
### `data/vacancies.csv`
`id, резюме, найдено, исследовано, компания, вакансия, url, вилка, формат, релевантность, fit_score, важное, треб_общие, треб_ключевые, треб_нишевые, статус, топ10, отклик, повтор_не_ранее, примечания`
- `резюме`: R1 / R2 — для какого резюме ведётся вакансия. Ключ — `id`+`резюме` (одна строка на пару «вакансия × резюме»; если вакансия подходит к обоим резюме — две строки)
- `найдено` / `исследовано`: дата попадания в поиск / дата открытия и извлечения требований (пусто = в пуле, не открыта)
- `треб_общие` / `треб_ключевые` / `треб_нишевые`: требования в 3 слоях (базовые для роли / ядро вакансии / редкие специфичные), фразы через `;`
- `статус`: не просмотрена (в пуле) → проанализирована (открыта) → рассматриваю (релевантна, кандидат в топ-10) → отклик → ответ → собеседование → оффер / отказ / закрыта
- `топ10`: «да» — отобрана для отклика (топ-10 на резюме)
- `релевантность`: высокая / средняя / низкая (до открытия — «не оценена»)
- `fit_score`: число 1–10 — соответствие кандидата вакансии (заполняет классификатор LLM; `pick_top10.py` сортирует по нему; до классификации — пусто)
- `повтор_не_ранее`: дата, ранее которой повторный отклик не делается (отклик + 1 месяц)

### `data/applications.csv`
`вакансия_id, резюме, дата, компания, вакансия, гипотеза, кастомизация, статус, примечания`
- `вакансия_id` + `резюме` — ключ (ссылка на `data/vacancies.csv`); одна строка на отклик
- `резюме`: R1 / R2 — с каким резюме сделан отклик
- `дата`: дата отклика (YYYY-MM-DD)
- `гипотеза`: почему откликнулись / чего ожидаем
- `кастомизация`: что адаптировали в отклике (сопроводительное, акценты)
- `статус`: отправлен → просмотрен → приглашение → собеседование → оффер / отказ
- `примечания`: исход, выводы

### `data/vacancies_research.csv` (append-only)
Событие исследования: `дата, id, резюме, компания, вакансия, треб_общие, треб_ключевые, треб_нишевые, вилка, формат, релевантность, топ10`. Только дописывать (история для динамики требований).

## Файлы проекта
| Файл | Назначение |
|---|---|
| `docs/process.md` | **Точка входа:** порядок цикла (1 → 2 → отклики → 3 → 4) + ссылки на процессные скиллы |
| `config.json` | **Параметры процесса:** цели (100 вакансий на исследование, топ-10 на отклик, батчи ~10), период цикла (7 дней), кулдауны (повторный отклик 30 дней, поднятие резюме 7 ч), окно статистики (3 недели), `fetch.concurrency`/`fetch.delay_min`/`fetch.delay_max`/`fetch.batch_limit` (конкурентность и задержки HTTP-сбора), `search.early_exit_known_threshold` (early exit поиска) |
| `data/PROFILE.md` | Профиль пользователя: текущая работа, цели, критичные ограничения. **Персональный** — в `.gitignore`, создаётся из `data/PROFILE.example.md` при инициализации (скилл `hh-init`) |
| `data/PROFILE.example.md` | Шаблон `data/PROFILE.md` (плейсхолдеры) — в репозитории |
| `data/vacancies.csv` | Локальная БД вакансий и истории откликов, **сгруппирована по резюме** (колонка `резюме`, ключ `id`+`резюме`). **Персональный** — в `.gitignore`, шаблон: `data/vacancies.example.csv` |
| `data/applications.csv` | Журнал откликов, **сгруппирован по резюме (R1/R2)**: каждый отклик (гипотеза, кастомизация, статус, исход). **Персональный** — шаблон: `data/applications.example.csv` |
| `data/vacancies_research.csv` | Лог исследований вакансий (append-only, для динамики требований). **Персональный** — шаблон: `data/vacancies_research.example.csv` |
| `data/resumes.md` | Список резюме + история изменений и их влияние на метрики (базовая линия, что меняли по циклам). **Персональный** — шаблон: `data/resumes.example.md` |
| `data/cycles.md` | Журнал циклов. **Персональный** — шаблон: `data/cycles.example.md` |
| `data/stats.md` | Статистика (графики: отклики/приглашения/отказы/исследовано/безответа по неделям и дням) — **генерируется** `scripts/stats.py` из `data/`, не редактировать вручную; в `.gitignore` |
| `data/hh-resumes-report.md` | Отчёт по состоянию резюме (базовый). **Персональный** |
| `data/resume-audit.md` | Аудит резюме + согласованный план правок. **Персональный** |
| `.gitignore` | Персональные данные (`data/PROFILE.md`, `data/*.csv`, `data/*.md`) и временные файлы (`.scratch/`, `.playwright-mcp/`) — не коммитить |
| `scripts/storage.py` | Базовый слой для `data/*.csv`/`state.json`/`PROFILE.md`: атомарная запись, единые ранги статусов, `advance_status` (forward-only) |
| `scripts/hh_text.py` | HTML→строка, парсинг деталей вакансии (stdlib) |
| `scripts/fetch_hh.py` | HTTP-сбор деталей вакансий без браузера (asyncio/httpx, конкурентно; `fetch.concurrency`, `fetch.delay_min`/`fetch.delay_max`, лимит `fetch.batch_limit`): `--queue <triage_{resume}.json>`/`--details <id...>`, `--cooldown <N>` (пауза между R1/R2), `--json`; вывод `details_r{N}_*.json`; капча → exit 2 |
| `scripts/known_check.py` | Early exit поиска: сколько ID со страницы уже в `state.json` (порог `search.early_exit_known_threshold`); `--resume R1\|R2 --file/--ids --json`; exit 10 = стоп пагинации |
| `scripts/cdp_actions.py` | Мутации hh.ru через CDP (порт 9222, `connect_over_cdp`): `apply` (guard → клик → запись), `boost`, `chats` (≤5), `status`; капча → exit 2 |
| `scripts/triage_vacancies.py` | Детерминированный префильтр поиска: скоринг кандидатов, `fetch_queue` → `triage_{resume}.json`; `--resume R1\|R2\|both --json` |
| `scripts/apply_triage.py` | Применение триажа/классификации к CSV: фаза pool (всегда) / research (`--classified PATH` — JSON-массив `{id, req_common, req_key, req_niche, relevance, important, fit_score}`; `fit_score` 1–10, `top10` НЕ пишется) |
| `scripts/pipeline.py` | Оркестрация шага 2: поиск → триаж → пул → очередь; `--resume R1\|R2\|both --json` |
| `scripts/sync_negotiations.py` | Шаг 1: синхронизация статусов откликов из переговоров (`--files <negotiations_p*.json> --json`; forward-only; чаты — только отчёт) |
| `scripts/record_apply.py` | Запись отклика в CSV: guard → `applications.csv` (статус=отправлен) → `vacancies.csv` (статус=отклик, `повтор_не_ранее`); `--vacancy-id --resume R1\|R2 --json` |
| `scripts/extract_negotiations.js` | Извлечение ленты переговоров (Playwright MCP, `page.evaluate`) → JSON `{url, page, total, tabs, items, chats}` |
| `scripts/test_*.py` | Детерминированные тесты (stdlib): `test_storage.py`, `test_hh_text.py`, `test_fetch_hh.py`, `test_triage.py`, `test_sync_negotiations.py`, `test_record_apply.py`, `test_pipeline.py` |
| `scripts/stats.py` | Детерминированный генератор `data/stats.md` из `data/*.csv` |
| `scripts/extract_search.js` | Извлечение страницы поиска «вакансии по резюме» (Playwright MCP, `page.evaluate`) → JSON `{page, resume, total, items}` |
| `scripts/extract_vacancy.js` | Извлечение деталей вакансии (Playwright MCP): вилка, локация, условия, remote, требования, обязанности |
| `scripts/batch_extract.js` | Батчевый обход вакансий (run_code_unsafe): открыть список ID и извлечь детали каждого (фолбэк для `fetch_hh.py`) |
| `scripts/merge_vacancies.py` | Мерж/дедуп извлечений поиска + KNOWN-флаги из CSV (альтернатива `pipeline.py`) |
| `scripts/analyze_requirements.py` | Анализ динамики требований по `data/vacancies_research.csv`: частоты по слоям, новые требования по месяцам |
| `scripts/guard_check.py` | Предотклик-проверки: исключённые компании, повторный отклик (кулдаун), лимиты; `--vacancy-id`/`--company`, `--json` (exit 0 = ok, 1 = блок) |
| `scripts/validate_data.py` | Целостность `data/*.csv` (схемы, дубли ключей, даты, URL); `--files <...> --json` (exit 0 = ok, 1 = ошибки) |
| `scripts/score_resume.py` | Скоринг резюме по эталонным требованиям вакансий; `--resume-text <path> [--before <path>] --json` (эталон `data/golden_vacancies.json`) |
| `scripts/status.py` | Компактный JSON-снимок состояния БД (прогресс, `active_top10` по `fit_score`); `--json` — вместо ручного grep/wc по CSV |
| `scripts/pick_top10.py` | Детерминированный отбор топ-10: сброс старых `топ10=да`, сортировка по убыванию `fit_score` + свежести, исключение `релевантность=низкая` и блэклиста; `--resume R1\|R2 --top N --json` |
| `scripts/merge_classified.py` | Мерж/дедуп частичных классификаций LLM (`cls_{resume}_NN.json`): валидация `id, relevance, fit_score, req_common, req_key, req_niche`; `--pattern`/`--parts --out --json` |
| `scripts/extract_skills.py` | Словарный предразбор навыков по `references/skills_taxonomy.json` (для `pre_matched` в `for_llm`); `load_taxonomy()`, `extract_from_text()` |
| `references/skills_taxonomy.json` | Таксономия канонических навыков (синонимы + базовый слой) для предразбора `pre_matched` |
| `data/state.json` | Реестр обработанных ID вакансий (инкрементальный обход). **Персональный** — шаблон: `data/state.example.json` |
| `data/golden_vacancies.json` | Эталонные вакансии для `score_resume.py`. **Персональный** — шаблон: `data/golden_vacancies.example.json` |
| `.opencode/opencode.json` | Конфиг оркестратора (разрешения) — локально, без секретов |
| `.opencode/agents/{hh-scraper,resume-critic}.md` | Субагенты: батчевый парсинг вакансий / read-only ревью резюме |
| `.opencode/commands/{hh-init,hh-cycle,hh-check,hh-apply}.md` | Slash-команды opencode: инициализация / цикл / проверка откликов / отклики |
| `.opencode/plugins/hh-guardrails.ts` | Плагин guardrails: `tool.execute.before` → `guard_check.py` (блок отклика), `tool.execute.after` → `validate_data.py` (предупреждение о схеме CSV) |
| `plans/product_plan.md` | Генплан SaaS-превращения (цели, архитектура, этапы, решения) |
| `plans/stages/01…09-*.md` | Этапы SaaS-разработки: задачи + критерии приёмки; статусы обновлять по мере выполнения |
| `docs/architecture.md` | Архитектурные решения SaaS (платформа, слои, сети, env, образы, данные) |
| `pyproject.toml` | Упаковка Python (core + backend.app), зависимости, конфиги ruff/mypy/pytest/import-linter |
| `core/` | Доменное ядро SaaS (модели, storage, pipeline, LLM, sources); не зависит от fastapi (import-linter) |
| `backend/` | FastAPI-приложение: `app/` (config/main/db/models), `alembic/` (миграции), `Dockerfile`, `entrypoint.sh` (alembic upgrade head → uvicorn) |
| `frontend/` | Next.js 15 (App Router, TS): `app/` (layout, page, healthz), `lib/api.ts` (клиент API), `Dockerfile` (standalone) |
| `infra/docker/browser/` | Dockerfile + entrypoint браузера (Xvfb :99, x11vnc :5901, Chromium CDP :9222) |
| `infra/scripts/gen_secrets.py` | Генерация секретов .env (JWT_SECRET, FERNET_KEY, POSTGRES_PASSWORD) |
| `docker-compose.yml` | Полный стек: postgres, redis, api (host-сеть), web (bridge), browser (host-сеть); env из `${ENV_FILE:-.env.dev}` |
| `docker-compose.dev.yml` | Dev-оверрайды: hot-reload api + verbose-логи |
| `.env.example` | Шаблон переменных окружения (единственный env в git); `.env.dev/.env.test/.env.prod` — gitignored |
| `.github/workflows/ci.yml` | CI: ruff + mypy + lint-imports + alembic + pytest; lint + typecheck + build фронтенда; сборка образов |
| `.github/workflows/deploy.yml` | Деплой compose+ssh: сборка/пуш образов в GHCR → dev (push main) / prod (tag v*, manual approval) |
| `tests/` | Pytest: обёртки legacy-тестов `scripts/test_*.py` (subprocess, exit 0) |

## Команды
**SaaS (dev):**
- `python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"` — локальное окружение (PEP 668: без venv pip не ставит).
- `.venv/bin/ruff check .` / `.venv/bin/mypy` / `.venv/bin/lint-imports` / `.venv/bin/pytest` — качество и тесты (testpaths=tests).
- `cp .env.example .env.dev && docker compose --env-file .env.dev up -d` — полный стек (web/api/postgres/redis/browser); dev-оверрайды: `-f docker-compose.yml -f docker-compose.dev.yml`. Все команды `docker compose` — с `--env-file .env.dev` (интерполяция compose не читает цель `env_file`; без флага секреты/порты/пути — дефолты).
- `docker compose --env-file .env.dev ps` (healthy), `curl localhost:8000/healthz`, `curl localhost:8000/readyz` — проверка.
- `python3 infra/scripts/gen_secrets.py --file .env.prod` — секреты.

**Личный пайплайн:**
- `python3 scripts/stats.py [--date YYYY-MM-DD]` — генерация `data/stats.md` из `data/*.csv` (детерминированно; файл не редактировать вручную).
- `python3 scripts/analyze_requirements.py` — динамика требований по `data/vacancies_research.csv` (частоты по слоям, новые по месяцам).
- `python3 scripts/merge_vacancies.py .scratch/vac/*.json` — мерж/дедуп извлечений поиска + KNOWN-флаги из CSV.
- `python3 scripts/guard_check.py --vacancy-id <id> --json` — предотклик-проверки (исключённые компании, кулдаун, лимиты); exit 0 = ok, 1 = блок.
- `python3 scripts/validate_data.py --files vacancies.csv applications.csv --json` — целостность `data/*.csv`; exit 0 = ok, 1 = ошибки.
- `python3 scripts/score_resume.py --resume-text <path> [--before <path>] --json` — скоринг резюме по эталонным требованиям вакансий.
- `python3 scripts/pipeline.py --resume both --json` — шаг 2: триаж поиска + пул в `data/vacancies.csv` + очередь `fetch_queue` → `.scratch/vac/triage_{resume}.json` (без браузера).
- `python3 scripts/fetch_hh.py --queue .scratch/vac/triage_r1.json --json` — конкурентный HTTP-сбор деталей по очереди (asyncio/httpx; капча → exit 2 → решить вручную через VNC и повторить).
- `python3 scripts/known_check.py --resume R1 --file .scratch/vac/r1_p3.json --json` — early exit поиска: known ID со страницы vs `state.json` (exit 10 = стоп пагинации).
- `python3 scripts/cdp_actions.py status|apply|boost|chats` — мутации hh.ru через CDP (:9222): `apply --id <id> --resume R1 --letter <письмо> --hypothesis <h> --customization <c>` (guard → клик → запись), `boost [--resumes R1,R2]`, `chats --ids <id,id>`; капча → exit 2.
- `python3 scripts/apply_triage.py --resume R1 --json` — фаза pool; `--classified PATH` — фаза research по классификации LLM.
- `python3 scripts/status.py --json` — компактный снимок состояния БД (прогресс, `active_top10` по `fit_score`); вместо ручного grep/wc по CSV.
- `python3 scripts/pick_top10.py --resume R1 --top 10 --json` — детерминированный отбор топ-10 по убыванию `fit_score` (+ свежесть).
- `python3 scripts/merge_classified.py --pattern ".scratch/vac/cls_r1_*.json" --out .scratch/vac/classified_r1.json --json` — мерж/дедуп частичных классификаций LLM.
- `python3 scripts/sync_negotiations.py --files .scratch/vac/negotiations_p*.json --json` — шаг 1: синхронизация статусов откликов (forward-only).
- `python3 scripts/record_apply.py --vacancy-id <id> --resume R1 --json` — запись отклика (guard → applications → vacancies).
- Тесты: `python3 scripts/test_storage.py`, `python3 scripts/test_hh_text.py`, `python3 scripts/test_fetch_hh.py`, `python3 scripts/test_triage.py`, `python3 scripts/test_triage_llm.py`, `python3 scripts/test_sync_negotiations.py`, `python3 scripts/test_record_apply.py`, `python3 scripts/test_pipeline.py`, `python3 scripts/test_merge_classified.py` (или `.venv/bin/pytest`).
- Playwright MCP: `scripts/extract_search.js`, `scripts/extract_vacancy.js` (через `page.evaluate`), `scripts/batch_extract.js` (через `run_code_unsafe`, заполнить `IDS`), `scripts/extract_negotiations.js` (лента переговоров).

## Ключевые пути
- **Точка входа — процесс запуска цикла:** `docs/process.md`
- Процессные скиллы: `hh-check-applications`, `hh-vacancy-search`, `hh-apply`, `hh-resume-edit`
- Профиль пользователя (текущая работа, цели, ограничения): `data/PROFILE.md`
- БД вакансий и откликов: `data/vacancies.csv`
- Лог исследований вакансий (динамика требований): `data/vacancies_research.csv`
- Резюме: список + история изменений: `data/resumes.md`
- Журнал циклов: `data/cycles.md`
- Журнал откликов: `data/applications.csv`
- Реестр обработанных вакансий (инкрементальный обход): `data/state.json`
- Эталонные вакансии (для скоринга резюме): `data/golden_vacancies.json`
- Статистика (генерируется): `data/stats.md` — скрипт `scripts/stats.py`
- Отчёт по резюме hh.ru: `data/hh-resumes-report.md`
- Профиль браузера: `/home/ayaal/.pw-mcp-profile`
- VNC-пароль (plaintext): `~/.vnc/vnc-password.txt`
- Docker: `docker-compose.yml` (полный стек), `backend/Dockerfile`, `frontend/Dockerfile`, `infra/docker/browser/{Dockerfile,entrypoint.sh}`; история миграции: `.scratch/docker/MIGRATION.md`
- Лог Remmina: `/tmp/remmina_log_file.log`

## Инфраструктура
Браузерный стек (сервер без десктопа) — docker-compose (полный стек, см. `docker-compose.yml`), сервис `browser` (образ `hh-playwright-browser:local`, база `mcr.microsoft.com/playwright:v1.64.1-noble`; Dockerfile: `infra/docker/browser/`):
- `entrypoint.sh` (PID 1): Xvfb `:99` (1920×1080×24, wait-loop `xdpyinfo`) → x11vnc `:5901` (localhost, пароль `~/.vnc/passwd`) → Chromium с CDP `:9222` (`--user-data-dir /home/pwuser/pw-profile` = bind `~/.pw-mcp-profile`, `DISPLAY=:99`, `--no-sandbox`)
- `network_mode: host` — CDP на `127.0.0.1:9222` хоста (Chrome 136+ биндит DevTools только на loopback, `--remote-debugging-address` игнорируется), VNC на `127.0.0.1:5901`
- `user: "1000:1000"` — профиль `~/.pw-mcp-profile` принадлежит uid 1000 (pwuser в образе = uid 1001 → EACCES)
- Playwright MCP (`.opencode/opencode.jsonc`) — `--cdp-endpoint http://localhost:9222`: подключается к тому же браузеру, не запускает свой
- Python-скрипты (`scripts/cdp_actions.py`) — `playwright.sync_api.connect_over_cdp("http://localhost:9222")`

| Компонент | Назначение | Проверка |
|---|---|---|
| `browser` (контейнер) | Xvfb :99 + x11vnc :5901 + Chromium CDP :9222 | `python3 scripts/cdp_actions.py status` (exit 0 = работает); `docker compose --env-file .env.dev ps` (healthy) |

Запуск (после перезагрузки/впервые): `cd /home/ayaal/app/ai-job-hunter && docker compose --env-file .env.dev up -d` (автозапуск: `restart: unless-stopped`). Логи: `docker logs browser`. Перезапуск: `docker compose --env-file .env.dev restart` (смена конфига — `--env-file .env.dev up -d --force-recreate`).
Миграция со старого контейнера `hh-browser`: остановить его, поднять сервис `browser` (тот же образ и mounts), проверить CDP `curl localhost:9222/json/version`.
Капча (exit 2) → решить вручную через VNC (Remmina), затем повторить команду.
Один профиль браузера на всё окружение: не запускать второй Chromium на `~/.pw-mcp-profile` (lock-конфликт).
Старые systemd-юниты — disabled + masked (файлы в `~/.config/systemd/user.bak/`); откат: `docker compose --env-file .env.dev down && systemctl --user unmask xvfb x11vnc hh-browser && mv ~/.config/systemd/user.bak/{xvfb,hh-browser,x11vnc}.service ~/.config/systemd/user/ && systemctl --user enable --now xvfb x11vnc hh-browser`.

Sandbox: Ubuntu 24.04+/AppArmor блокирует unprivileged user namespaces (ошибка «No usable sandbox!») — в `entrypoint.sh` стоит `--no-sandbox` (выделенный автоматизационный браузер в контейнере).
