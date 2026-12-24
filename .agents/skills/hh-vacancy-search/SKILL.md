---
name: hh-vacancy-search
description: "Поиск и исследование вакансий hh.ru по резюме (R1/R2): пул в CSV, требования в 3 слоях, топ-10 (шаг 2 цикла). Use when: «найди вакансии», «поищи вакансии», «обнови пул», «сделай топ-10», «исследуй вакансии», шаг 2 цикла проекта /home/ayaal/app/hh."
---

# Поиск вакансий hh.ru (шаг 2 цикла)

Проект: `/home/ayaal/app/hh`. Рабочие инструкции пайплайна с ловушками; порядок цикла — `docs/process.md`.
Параметры — `config.json` в корне проекта (`research.target_per_resume`, `research.batch_size`, `applications.top_n_per_resume`, `search.early_exit_known_threshold`, `fetch.concurrency`); при расхождении с текстом конфиг приоритетен.

## Когда
Один раз за цикл (шаг 2 в `docs/process.md`) или по прямому запросу.

## Пререквизиты
- Браузер: Chromium с CDP `:9222` (docker-контейнер `hh-browser`, профиль `~/.pw-mcp-profile`, `DISPLAY=:99`); Playwright MCP подключается через `--cdp-endpoint http://localhost:9222`; залогинен в hh.ru.
- Резюме: **R1** (AI-направление), **R2** (PHP/Backend-направление) — хэши и названия — в `data/PROFILE.md` (секция «Резюме»).
- `data/vacancies.csv` (ключ `id`+`резюме`), `data/vacancies_research.csv` (append-only лог исследований), `data/state.json` (реестр обработанных ID).
- Скрипты: `scripts/extract_search.js`, `scripts/known_check.py` (early exit), `scripts/pipeline.py`, `scripts/fetch_hh.py` (конкурентный HTTP), `scripts/apply_triage.py`, `scripts/analyze_requirements.py` (фолбэк: `scripts/batch_extract.js`, `scripts/extract_vacancy.js`, `scripts/merge_vacancies.py`).

## Цель
Для каждого резюме (R1 и R2 **отдельно**, сначала R1) исследовать **не менее 100 вакансий** (`config.json`: `research.target_per_resume`), сохранить **весь** пул в `data/vacancies.csv`, извлечь требования **в 3 слоях** и выделить **топ-10** для откликов (`config.json`: `applications.top_n_per_resume`).

## Алгоритм
1. **Поиск по резюме:** открыть `https://hh.ru/search/vacancy?resume={hash}&hhtmFrom=resume` (hash из пререквизитов). Заголовок «Найдено N подходящих вакансий» = размер пула; сортировка — по релевантности.
2. **Извлечение страниц** (первые страницы — самые релевантные; пагинация `&page=N`):
    - `mkdir -p .scratch/vac`; на каждой странице поиска выполнить `scripts/extract_search.js` через `page.evaluate` → JSON `{page, resume, total, count, items}`.
    - Сохранить в `.scratch/vac/{r1|r2}_p{N}.json` — **строчный префикс** `r1_`/`r2_` (скрипт мержа группирует по имени файла).
    - После каждой страницы — **early exit**: `python3 scripts/known_check.py --resume R1 --file .scratch/vac/r1_p{N}.json --json` — exit 10 (большинство ID уже в `state.json`, порог `search.early_exit_known_threshold`) → стоп пагинации для этого резюме.
    - Идти по страницам, пока не наберётся 100+ уникальных вакансий на резюме (или пока не исчерпан пул, если `total` меньше, или пока не сработал early exit).
3. **Триаж + пул + очередь (детерминированно):** `python3 scripts/pipeline.py --resume both --json` — мерж/дедуп поиска, скоринг кандидатов (ключевые слова из `config.json`), весь пул в `data/vacancies.csv` (новые ID → `статус=не просмотрена`; исключённые компании → `отсеяна_авто` + примечание + пометка в `state.json`), очередь `fetch_queue` → `.scratch/vac/triage_{resume}.json`. (Альтернатива — `python3 scripts/merge_vacancies.py .scratch/vac/r*_p*.json`.)
4. **Детали кандидатов (HTTP, без браузера, конкурентно asyncio/httpx):** `python3 scripts/fetch_hh.py --queue .scratch/vac/triage_r1.json --json` (и r2; конкурентность `fetch.concurrency`, джиттер `fetch.jitter_max` из `config.json`) → `.scratch/vac/details_r{N}_*.json` (вилка, локация, условия, remote, требования, обязанности).
    - Капча → exit 2: решить вручную (Remmina/VNC) и повторить; систематические ошибки HTTP → фолбэк на браузер: `scripts/batch_extract.js` (run_code_unsafe, заполнить `IDS`, **≤5 ID на вызов** — MCP-таймаут ~30 с) или сабагент `@hh-scraper`.
5. **Классификация (LLM):** по деталям — 3 слоя требований: `треб_общие` (базовые для роли/уровня), `треб_ключевые` (ядро именно этой вакансии), `треб_нишевые` (редкие/специфичные); релевантность (высокая / средняя / низкая) по `data/PROFILE.md`; `важное`; `топ10` (шаблон — `assets/requirements_3layer_template.md`). Результат — JSON-массив объектов `{id, req_common, req_key, req_niche, relevance, important, top10}` (только интеллектуальные поля; вилка/формат/компания берутся из деталей детерминированно).
6. **Применение (фаза research):** `python3 scripts/apply_triage.py --resume R1 --classified PATH --json` — `исследовано=сегодня`, вилка, формат, релевантность, 3 слоя, `статус=проанализирована` (или `рассматриваю`, если релевантна), допись в `data/vacancies_research.csv`. Статус не откатывается, если вакансия уже в конвейере откликов.
7. **Топ-10 на резюме:** проверить помеченные `топ10=да` (релевантность + вилка + формат + цели из `data/PROFILE.md`) и предложить пользователю для откликов (скилл `hh-apply`).
    - **Сначала исключить компании из таблицы «Исключённые компании» в `data/PROFILE.md`** — такие вакансии не попадают в топ.
    - **Не откликаться самостоятельно** — только по сигналу пользователя.
8. **Динамика:** `python3 scripts/analyze_requirements.py` — сводка частот/трендов требований по слоям (включить в отчёт цикла).

## Стоп-правила (guardrails)
- **Максимум 2 попытки** на закрытие модального окна или переход по пагинации — не зацикливаться; не сработало за 2 попытки → остановиться и сообщить пользователю.
- **Капча** — немедленная остановка батча: сохранить прогресс (что уже обработано), не продолжать; запросить у пользователя ручное решение через Remmina (VNC, DISPLAY=:99).
- **Закрытие вкладок Playwright** — обязательно после каждого батча (закрыть все открытые вкладки перед завершением).

## Ловушки
Подробные ловушки hh.ru — `references/hh_traps.md`. Ключевое:
- Пагинация `&page=N` не синхронизирована с контентом — проверять реальное содержимое (первый ID / total), не доверять URL.
- Имена файлов — строчный префикс `r1_`/`r2_`, иначе мерж сгруппирует как «R?».
- Читать accessibility-снапшоты, не скриншоты.
- **Один браузер на всё окружение** (CDP :9222) — не запускать второй Chromium на `~/.pw-mcp-profile` (lock-конфликт).

## Результат
- Не менее 100 исследованных вакансий на резюме, весь пул в `data/vacancies.csv`.
- По каждой открытой вакансии требования в 3 слоях; события дописаны в `data/vacancies_research.csv`.
- Топ-10 на резюме помечен (`топ10=да`) и предложен пользователю.
- Сводка динамики требований (`analyze_requirements.py`).
