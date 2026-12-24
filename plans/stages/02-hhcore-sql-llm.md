# Этап 2: core-библиотека + SQL-хранилище + LLM-слой

> Статус: готово · Оценка: 2 нед. · Зависимости: этап 1
> Источник: `product_plan.md`, Фаза 0
> Прогресс: фазы A–D + docs/sources готовы. A (foundation):
> core-пакет (dates/status/profile/models/workspace), Storage ABC + CsvStorage + SqlStorage,
> alembic 0002 (8 core-таблиц), 18 тестов storage. B (порт логики): 13 модулей (triage/apply_triage/
> pick_top10/guard/record/sync/stats и др.), 97 тестов. C (LLM + источники): core/llm (client
> OpenAI/Anthropic, tasks, prompts, Fernet; 27 тестов), core/sources (JobSource ABC, HHSource:
> NAPI/seed search + SSR fetch + CDP apply/sync/boost/chats, ManualSource, фабрика get_source;
> 33 тестов). D (headless-цикл + импорт + thin-алиасы): core/cycle.py — run_cycle (search→triage→
> fetch→pool→классификация LLM/детерминированная→research→top10→JSON-отчёт), CLI main(), 9 тестов;
> core/migrate_csv.py — импорт data/*.csv → Postgres по user_id (dry-run без БД, research append
> только при пустой таблице, CLI), 4 теста; alembic 0003 (relevance → TEXT, реальные заметки до 50 симв.);
> 16 scripts/ → deprecated thin-алиасы над core/ (forward на core.<module>.main()), 7 legacy-тестов
> переписаны на импорт из core/ (Workspace + ws.storage), личный пайплайн работает через системный
> python3 (без sqlalchemy).
> Задача 3 (ролевые профили и слоты резюме): core/roles.py (дефолтные наборы слов по ролям
> developer/pm/qa/devops, resolve_keywords — явные слова слота иначе дефолты роли, list_slots —
> resumes → config.keywords → config.slot_roles → R1); Storage ABC + CsvStorage (data/resumes.json)
> + SqlStorage (таблица resumes): load_resumes/upsert_resume; динамические слоты в triage_vacancies
> (merge_search по префиксу слота), pick_top10, cycle (run_cycle: resumes=None → активные слоты),
> apply_triage (валидация --resume); 28 новых тестов (roles 20 + resumes CSV/SQL 8).
> Задача 7 (тесты с тестовой БД): 3 SQL-теста — ранги статусов (forward-only), триаж
> (исключения из SQL state/profile), топ-10 (pick против SqlStorage); CI — postgres:16 service.
> Итого 228 тестов (214 passed + 14 skipped без DB; 228 passed с SQL). Ruff/mypy/lint-imports зелёные.
> Приёмка: персональные данные мигрированы в Postgres (core.migrate_csv, user_id=1),
> личный пайплайн работает через core (thin-алиасы + SqlStorage). Этап 2 завершён.

## Цель

Превратить `scripts/` в импортируемую библиотеку `core` с SQL-хранилищем (Postgres) и LLM-слоем в коде.
Результат: полный headless-цикл без агента (поиск → fetch → классификация → топ-10 → отчёт).

## Задачи

### 1. Пакет core
- [x] Скрипты → импортируемые функции, CLI остаётся тонкой обёрткой (argparse поверх тех же функций):
  pipeline, triage_vacancies, fetch, apply_triage, pick_top10, cdp_actions, sync_negotiations, record_apply, guard_check, stats, analyze_requirements, score_resume, status, known_check, merge_classified, extract_skills
- [x] Headless-цикл `core/cycle.py`: `run_cycle` (search→triage→fetch→pool→классификация
  LLM/детерминированная→research→top10→JSON-отчёт) + CLI `main()` (демо-пользователь);
  ошибка резюме (SourceError) не прерывает остальные; 9 тестов (MockSource+MockLLM)
- [x] `scripts/` убирается (или остаётся как deprecated-алиасы) — личный пайплайн работает через core

### 2. Хранилище: CSV → Postgres
- [x] Схема (из контрактов AGENTS.md): `vacancies`, `applications`, `vacancies_research`, `state`, `profile`, `resumes`, `resumes_history`, `cycles` (core/models.py, `core_metadata`)
- [x] `user_id` во всех таблицах (мульти-тенантность с первого дня)
- [x] `storage.py` сохраняет API (атомарная запись, ранги статусов, forward-only `advance_status`), получает SQL-бэкенд (`Storage` ABC + `CsvStorage` + `SqlStorage`, фабрика `get_storage`)
- [x] `Workspace(user_id)`: конфиг, пути, state — параметризованы (CSV mode → data_dir; SQL mode → db_url)
- [x] Alembic-миграции (0001 meta, 0002 core-таблицы; hand-written, т.к. core-таблицы на отдельном `core_metadata`)
- [x] Миграция CSV → SQL (`core/migrate_csv.py`: импорт data/*.csv → Postgres по user_id; dry-run без БД; research — append только при пустой таблице (идемпотентность); CLI `python -m core.migrate_csv`; 4 теста)

### 3. Ролевые профили и слоты резюме
- [x] Ключевые слова триажа и слоты резюме параметризуются по ролям (разработчик / PM / QA / DevOps)
- [x] Дефолтные наборы слов по ролям
- [x] Таблица `resumes` (slot, role, resume_hash, keywords); R1/R2 → пользовательские слоты

### 4. Абстракция источника (JobSource, мульти-сурсность)
- [x] Python-протокол `JobSource` в `core/sources/`: `capabilities`, `search(resume_slot)`, `fetch_details(ids)`, `apply(vacancy_id, resume_slot, letter)`, `sync_statuses()`, `resume_*`
- [x] Общая схема данных: колонка `source`, ключ `(source, id)`; `fit_score` и 3 слоя требований — source-agnostic
- [x] hh.ru — первый адаптер (fetch + cdp_actions + переговоры)
- [x] Ручной режим для неподдерживаемых возможностей (пользователь делает сам, статусы импортирует вручную; цикл не блокируется)

### 5. Разведка источников
- [x] `docs/sources/habr.md`: доступ (API/HTML), флоу отклика, антибот, ToS, риски, оценка трудозатрат адаптера
- [x] `docs/sources/getmatch.md`: то же

### 6. LLM-слой (из агента в код)
- [x] `llm_client.py`: OpenAI-совместимый (base_url/api_key/model) + адаптер Anthropic
- [x] `llm_tasks.py`: классификация 3 слоя + fit_score (structured JSON, валидация вывода — аналог merge_classified), сопроводительные письма, критика резюме, сводка требований
- [x] Промпты и контракты переносятся из AGENTS.md/скиллов
- [x] Детерминированный режим без ключа: триаж по ключевым словам, детерминированный топ-10, без LLM-классификации
- [x] Ключи: шифрование (Fernet), не логируются; лимиты токенов на пользователя (применение лимитов — этап 3)

### 7. Тесты
- [x] pytest: storage (CSV + SQL; `tests/test_storage_core.py`, 26 тестов; SQL — опционально, skip если нет БД)
- [x] pytest с тестовой БД (postgres service): ранги статусов, триаж, топ-10 — 3 SQL-теста
  (`test_sql_status_rank_forward_only`, `test_sql_triage_exclusions`, `test_sql_pick_top10`);
  в CI — postgres:16 service (`.github/workflows/ci.yml`), локально — dev-БД (POSTGRES_*)
- [x] Контрактные тесты JobSource (mock-источник)
- [x] Тесты llm_tasks с mock-LLM (фиксированные JSON-ответы)
- [x] Тесты headless-цикла (`tests/test_cycle.py`, 9 тестов: MockSource+MockLLM, LLM/детерминированный пути, SourceError per-resume, сериализация отчёта)

## Критерии приёмки
- [x] Полный headless-цикл для демо-пользователя (без агента): поиск → fetch → классификация (LLM API) → топ-10 → JSON-отчёт (`core/cycle.py`, 9 тестов; CLI `python -m core.cycle`)
- [x] Персональные данные мигрированы в Postgres, личный пайплайн работает через core
  (миграция `core.migrate_csv` user_id=1: 515 вакансий, 32 отклика, 398 research,
  512 state, 1 excluded, 2 hashes; чтение через core SqlStorage подтверждено;
  CSV остаются исходником/бэкапом — миграция read-only по ним)
- [x] `docs/sources/habr.md` и `docs/sources/getmatch.md` заполнены

## Риски и заметки
- Миграция CSV → SQL персональных данных: бэкап перед миграцией.
- Вывод LLM: строгая валидация JSON (схема), retry при ошибке, фолбэк в детерминированный режим.
- ToS hh.ru: низкая частота, задержки — лимиты в конфиге.
