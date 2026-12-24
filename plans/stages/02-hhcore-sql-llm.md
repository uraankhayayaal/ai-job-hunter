# Этап 2: core-библиотека + SQL-хранилище + LLM-слой

> Статус: не начат · Оценка: 2 нед. · Зависимости: этап 1
> Источник: `product_plan.md`, Фаза 0

## Цель

Превратить `scripts/` в импортируемую библиотеку `core` с SQL-хранилищем (Postgres) и LLM-слоем в коде.
Результат: полный headless-цикл без агента (поиск → fetch → классификация → топ-10 → отчёт).

## Задачи

### 1. Пакет core
- [ ] Скрипты → импортируемые функции, CLI остаётся тонкой обёрткой (argparse поверх тех же функций):
  pipeline, triage_vacancies, fetch, apply_triage, pick_top10, cdp_actions, sync_negotiations, record_apply, guard_check, stats, analyze_requirements, score_resume, status, known_check, merge_classified, extract_skills
- [ ] `scripts/` убирается (или остаётся как deprecated-алиасы) — личный пайплайн работает через core

### 2. Хранилище: CSV → Postgres
- [ ] Схема (из контрактов AGENTS.md): `vacancies`, `applications`, `vacancies_research`, `state`, `profile`, `resumes`, `resumes_history`, `cycles`
- [ ] `user_id` во всех таблицах (мульти-тенантность с первого дня)
- [ ] `storage.py` сохраняет API (атомарная запись, ранги статусов, forward-only `advance_status`), получает SQL-бэкенд
- [ ] `Workspace(user_id)`: конфиг, пути, state — параметризованы
- [ ] Alembic-миграции; миграция CSV → SQL (скрипт импорта персональных данных)

### 3. Ролевые профили и слоты резюме
- [ ] Ключевые слова триажа и слоты резюме параметризуются по ролям (разработчик / PM / QA / DevOps)
- [ ] Дефолтные наборы слов по ролям
- [ ] Таблица `resumes` (slot, role, resume_hash, keywords); R1/R2 → пользовательские слоты

### 4. Абстракция источника (JobSource, мульти-сурсность)
- [ ] Python-протокол `JobSource` в `core/sources/`: `capabilities`, `search(resume_slot)`, `fetch_details(ids)`, `apply(vacancy_id, resume_slot, letter)`, `sync_statuses()`, `resume_*`
- [ ] Общая схема данных: колонка `source`, ключ `(source, id)`; `fit_score` и 3 слоя требований — source-agnostic
- [ ] hh.ru — первый адаптер (fetch + cdp_actions + переговоры)
- [ ] Ручной режим для неподдерживаемых возможностей (пользователь делает сам, статусы импортирует вручную; цикл не блокируется)

### 5. Разведка источников
- [ ] `docs/sources/habr.md`: доступ (API/HTML), флоу отклика, антибот, ToS, риски, оценка трудозатрат адаптера
- [ ] `docs/sources/getmatch.md`: то же

### 6. LLM-слой (из агента в код)
- [ ] `llm_client.py`: OpenAI-совместимый (base_url/api_key/model) + адаптер Anthropic
- [ ] `llm_tasks.py`: классификация 3 слоя + fit_score (structured JSON, валидация вывода — аналог merge_classified), сопроводительные письма, критика резюме, сводка требований
- [ ] Промпты и контракты переносятся из AGENTS.md/скиллов
- [ ] Детерминированный режим без ключа: триаж по ключевым словам, детерминированный топ-10, без LLM-классификации
- [ ] Ключи: шифрование (Fernet), не логируются; лимиты токенов на пользователя (применение лимитов — этап 3)

### 7. Тесты
- [ ] pytest с тестовой БД (postgres service): storage, ранги статусов, триаж, топ-10
- [ ] Контрактные тесты JobSource (mock-источник)
- [ ] Тесты llm_tasks с mock-LLM (фиксированные JSON-ответы)

## Критерии приёмки
- [ ] Полный headless-цикл для демо-пользователя (без агента): поиск → fetch → классификация (LLM API) → топ-10 → JSON-отчёт
- [ ] Персональные данные мигрированы в Postgres, личный пайплайн работает через core
- [ ] `docs/sources/habr.md` и `docs/sources/getmatch.md` заполнены

## Риски и заметки
- Миграция CSV → SQL персональных данных: бэкап перед миграцией.
- Вывод LLM: строгая валидация JSON (схема), retry при ошибке, фолбэк в детерминированный режим.
- ToS hh.ru: низкая частота, задержки — лимиты в конфиге.
