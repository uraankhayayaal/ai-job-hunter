---
description: "Запуск недельного цикла: шаг 1 (проверка откликов, sync_negotiations.py) → шаг 2 (детерминированный пайплайн: pipeline.py → fetch_hh.py (конкурентный HTTP) → LLM-классификация → apply_triage.py; early exit через known_check.py; @hh-scraper — фолбэк) → отклики по сигналу (cdp_actions.py apply) → шаг 3 (анализ резюме + @resume-critic) → шаг 4 (итоги)."
---
Запусти недельный цикл по `docs/process.md` (фиксированный порядок: 1 → 2 → отклики по сигналу → 3 → 4). Каждый шаг завершается записью в журналы.

1. **Шаг 1 — проверка откликов** (скилл `hh-check-applications`): открыть `hh.ru/applicant/negotiations`, на каждой странице ленты выполнить `scripts/extract_negotiations.js` (Playwright MCP, `page.evaluate`) → `.scratch/vac/negotiations_p{N}.json`, затем `python3 scripts/sync_negotiations.py --files .scratch/vac/negotiations_p*.json --json` (скрипт сам определяет R1/R2 по `vacancy_id`, forward-only по рангам; `unmatched` — разобрать вручную). Чаты — только отчёт (quick-reply — только с пользователем). Сообщить пользователю (новые приглашения/ответы по R1/R2, что требует действий).

2. **Шаг 2 — поиск вакансий** (скилл `hh-vacancy-search`): для каждого резюме (R1 и R2 **отдельно**, R1 первым) исследовать не менее 100 вакансий (`config.json`: `research.target_per_resume`).
    - **Детерминированный путь (основной):** страницы поиска — `scripts/extract_search.js` (браузер) → `.scratch/vac/r{N}_p{M}.json` (после каждой страницы — `python3 scripts/known_check.py --resume R1 --file .scratch/vac/r1_p{M}.json --json`, exit 10 → стоп пагинации); затем `python3 scripts/pipeline.py --resume both --json` (триаж + пул в `data/vacancies.csv` + очередь `fetch_queue`); `python3 scripts/fetch_hh.py --queue .scratch/vac/triage_r{N}.json --json` (детали через HTTP, без браузера, конкурентно asyncio/httpx; капча → exit 2 → решить через VNC и повторить); LLM-классификация по деталям (3 слоя требований, релевантность, `top10`) → JSON-массив `{id, req_common, req_key, req_niche, relevance, important, top10}` → `python3 scripts/apply_triage.py --resume R1 --classified PATH --json` (фаза research).
    - **Фолбэк (браузер):** при систематических ошибках `fetch_hh.py`/капче — делегировать сабагенту **@hh-scraper** (страницы поиска + детали через `batch_extract.js`, ≤5 ID на вызов; агент пишет детали в `.scratch/` и возвращает классификацию — ты прогоняешь `apply_triage.py`).
    - **Читать только агрегированные отчёты/JSON** — не парсить десятки страниц самому (экономия контекста).
    - Весь пул — в `data/vacancies.csv`; события исследований — в `data/vacancies_research.csv`; топ-10 на резюме (`топ10=да`).
    - Не откликаться сразу.

3. **Отклики по сигналу** (скилл `hh-apply`): после шага 2 предложить пользователю топ-10; откликаться **только по явному одобрению** (какая вакансия + какое резюме R1/R2). Основной путь: `python3 scripts/cdp_actions.py apply --id <id> --resume R1 --letter <письмо> --hypothesis <h> --customization <c>` (встроенный guard_check; exit 2 = капча → VNC). Фолбэк: `python3 scripts/guard_check.py --vacancy-id <id> --company <компания> --json` (exit 1 = блок) + браузер + `python3 scripts/record_apply.py --vacancy-id <id> --resume R1 --json`. Выборочно, не всё подряд.

4. **Шаг 3 — анализ резюме** (скилл `hh-resume-edit`): взять метрики цикла, сравнить требования вакансий с резюме, сформулировать правки. Перед фиксацией новой версии: `python3 scripts/score_resume.py --resume-text <новая> --before <старая> --json` + независимая критика **@resume-critic** (read-only анализ `data/` и `docs/`). Правки — только после одобрения пользователя.

5. **Шаг 4 — итоги** (скилл `hh-cycle-report`): перегенерировать `python3 scripts/stats.py` (строго после всех обновлений `data/`), записать блок цикла в `data/cycles.md`, заполнить «Влияние (метрики до → после)» в `data/resumes.md`, задать пользователю вопросы о новых фактах об опыте (для screening-вопросов).

Дополнительно к итогам: сводка требований к кандидатам (`python3 scripts/analyze_requirements.py`) + вопросы пользователю о его навыках.
