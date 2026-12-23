# AGENTS.md — инструкция для ИИ-агентов

Рабочая инструкция для ИИ-агентов (opencode / Codex / Claude Code), работающих в этом репозитории. Человек-ориентированное описание проекта (зачем, установка, быстрый старт) — в `README.md`.

## Проект
Автоматизация поиска работы на hh.ru через ИИ-агента: непрерывный поиск релевантных вакансий, выборочные отклики, итеративное улучшение резюме по метрикам (просмотры, приглашения). Долгоиграющий процесс: каждый цикл фиксируется в журналах, следующий цикл (и ИИ) видят историю.

## Точка входа
- **Первый запуск** (нет персональных файлов `data/PROFILE.md`, `data/*.csv`, `data/*.md`): скилл **`hh-init`** — создать их из шаблонов `*.example.*` и заполнить.
- **Запуск цикла:** читать **`docs/process.md`** — порядок шагов (1 → 2 → отклики по сигналу → 3 → 4) и ссылки на процессные скиллы.
- **Скиллы** (рабочие инструкции по шагам, `.agents/skills/`):
  - `hh-check-applications` — шаг 1: проверка откликов (приглашения/ответы)
  - `hh-vacancy-search` — шаг 2: поиск и исследование вакансий, топ-10
  - `hh-apply` — проведение откликов по сигналу
  - `hh-resume-edit` — шаг 3: анализ и правка резюме
  - `hh-cycle-report` — шаг 4: итоги цикла, журналы, статистика
  - `hh-init` — инициализация (первый запуск)
  - `hh-infra` — инфраструктура (Playwright MCP, Xvfb :99, x11vnc, Remmina)

## Субагенты и slash-команды
**Субагенты** (`.opencode/agents/`, запускает оркестратор):
- `@hh-scraper` — батчевый парсинг вакансий hh.ru (шаг 2): открывает страницы в своём контексте, извлекает детали (вилка, 3 слоя требований, формат) и возвращает агрегированный JSON. Стоп-правила: ≤2 попытки на закрытие модалки/пагинации; капча → стоп батча + сохранение прогресса + запрос ручного ввода (Xvfb/VNC); закрытие вкладок Playwright после каждой пачки. Фолбэк для детерминированного HTTP-пути (`scripts/fetch_hh.py`) при капче/ошибках.
- `@resume-critic` — read-only независимое ревью резюме (шаг 3): критика предложенной версии по требованиям вакансий перед фиксацией новой версии.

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
| 3. Подведение итогов | конец цикла | Показатели (просмотры, приглашения, ответы); заполнить «Влияние» в `data/resumes.md» (метрики до → после); обновить исходы откликов в `data/applications.csv`; анализ вакансий по релевантности; обновление `data/vacancies.csv` + `data/vacancies_research.csv`; статистика `python3 scripts/stats.py` → `data/stats.md`; сводка требований `scripts/analyze_requirements.py` → сообщить пользователю; задать пользователю вопросы о навыках |
| 4. Новый цикл | — | Повтор с фазы 1 |

## Критичные правила
- **Делегирование тяжёлого парсинга:** основной агент **не читает десятки страниц hh.ru напрямую в своём контексте** — батчевый поиск вакансий (шаг 2) делегируется сабагенту `@hh-scraper` (пачки по `research.batch_size` из `config.json`), а независимое ревью резюме (шаг 3) — сабагенту `@resume-critic`. Оркестратор работает только с агрегированными JSON-сводками (`--json`).
- **Детерминированный пайплайн (основной путь):** шаг 1 — `scripts/extract_negotiations.js` → `scripts/sync_negotiations.py` (статусы откликов, forward-only по рангам из `storage.py`); шаг 2 — `scripts/pipeline.py` (триаж + пул + очередь) → `scripts/fetch_hh.py` (детали через HTTP, без браузера; капча → exit 2) → классификация LLM → `scripts/apply_triage.py --classified` (research); отклик — `scripts/guard_check.py` (проверка) + `scripts/record_apply.py` (фиксация в CSV). Браузер и `@hh-scraper` — фолбэк при капче и ошибках HTTP.
- **Осторожные и выборочные отклики:** вакансий не так много — откликаться только на релевантные, не всё подряд.
- **Повторный отклик — только спустя 1 месяц** (дата фиксируется в поле `повтор_не_ранее` в CSV).
- **Исключённые компании (из профиля):** перед выбором на отклик и перед самим откликом сверять компанию со списком «Исключённые компании» в `data/PROFILE.md` — не открывать, не откликаться; резюме скрыты от них.
- **После каждого анализа** — сообщить пользователю краткую сводку требований к кандидатам и дополнительно спросить о его навыках.
- **Не фильтровать по вилке:** компании с высокой вилкой обычно не указывают её. Вилку в CSV записываем как есть («не указана» — нормально), а сигнал реальной вилки берём из **приглашений**: каждое приглашение от отклика фиксируем в CSV (`статус=приглашение`) и подмечаем в `data/cycles.md` — приглашение от компании без указанной вилки = вероятная высокая вилка.
- **Правки резюме** — только после одобрения пользователя; авто-репост при любом редактировании; кулдаун ручных поднятий — 7 ч; React-поля — нативный setter.
- **Персональные данные** — только в `data/` (в `.gitignore`); не выводить наружу, не коммитить.

## Контракты данных
### `data/vacancies.csv`
`id, резюме, найдено, исследовано, компания, вакансия, url, вилка, формат, релевантность, важное, треб_общие, треб_ключевые, треб_нишевые, статус, топ10, отклик, повтор_не_ранее, примечания`
- `резюме`: R1 / R2 — для какого резюме ведётся вакансия. Ключ — `id`+`резюме` (одна строка на пару «вакансия × резюме»; если вакансия подходит к обоим резюме — две строки)
- `найдено` / `исследовано`: дата попадания в поиск / дата открытия и извлечения требований (пусто = в пуле, не открыта)
- `треб_общие` / `треб_ключевые` / `треб_нишевые`: требования в 3 слоях (базовые для роли / ядро вакансии / редкие специфичные), фразы через `;`
- `статус`: не просмотрена (в пуле) → проанализирована (открыта) → рассматриваю (релевантна, кандидат в топ-10) → отклик → ответ → собеседование → оффер / отказ / закрыта
- `топ10`: «да» — отобрана для отклика (топ-10 на резюме)
- `релевантность`: высокая / средняя / низкая (до открытия — «не оценена»)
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
| `config.json` | **Параметры процесса:** цели (100 вакансий на исследование, топ-10 на отклик, батчи ~10), период цикла (7 дней), кулдауны (повторный отклик 30 дней, поднятие резюме 7 ч), окно статистики (3 недели) |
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
| `scripts/hh_text.py` | HTML→строки, парсинг деталей вакансии (stdlib) |
| `scripts/fetch_hh.py` | HTTP-сбор деталей вакансий без браузера: `--queue <triage_{resume}.json>`/`--details <id...>`, `--json`; выход `details_r{N}_*.json`; капча → exit 2 |
| `scripts/triage_vacancies.py` | Детерминированный пре-фильтр поиска: скоринг кандидатов, `fetch_queue` → `triage_{resume}.json`; `--resume R1\|R2\|both --json` |
| `scripts/apply_triage.py` | Применение триажа/классификации к CSV: фаза пул (всегда) / research (`--classified PATH` — JSON-массив `{id, req_common, req_key, req_niche, relevance, important, top10}`) |
| `scripts/pipeline.py` | Оркестрация шага 2: поиск → триаж → пул → очередь; `--resume R1\|R2\|both --json` |
| `scripts/sync_negotiations.py` | Шаг 1: синхронизация статусов откликов из negotiations (`--files <negotiations_p*.json> --json`; forward-only; чаты — только отчёт) |
| `scripts/record_apply.py` | Фиксация отклика в CSV: guard → `applications.csv` (статус=отправлен) → `vacancies.csv` (статус=отклик, `повтор_не_ранее`); `--vacancy-id --resume R1\|R2 --json` |
| `scripts/extract_negotiations.js` | Извлечение ленты negotiations (Playwright MCP, `page.evaluate`) → JSON `{url, page, total, tabs, items, chats}` |
| `scripts/test_*.py` | Детерминированные тесты (stdlib): `test_storage.py`, `test_hh_text.py`, `test_triage.py`, `test_sync_negotiations.py`, `test_record_apply.py`, `test_pipeline.py` |
| `scripts/stats.py` | Детерминированный генератор `data/stats.md` из `data/*.csv` |
| `scripts/extract_search.js` | Извлечение страницы поиска «вакансии по резюме» (Playwright MCP, `page.evaluate`) → JSON `{page, resume, total, items}` |
| `scripts/extract_vacancy.js` | Извлечение деталей вакансии (Playwright MCP): вилка, локация, условия, remote, требования, обязанности |
| `scripts/batch_extract.js` | Батч-обход вакансий (run_code_unsafe): открыть список ID и извлечь детали по каждой (фолбэк для `fetch_hh.py`) |
| `scripts/merge_vacancies.py` | Мерж/дедуп извлечений поиска + флаги KNOWN из CSV (альтернатива `pipeline.py`) |
| `scripts/analyze_requirements.py` | Анализ динамики требований из `data/vacancies_research.csv`: частоты по слоям, новые требования по месяцам |
| `scripts/guard_check.py` | Предотклик-проверка: исключённые компании, повторный отклик (кулдаун), лимиты; `--vacancy-id`/`--company`, `--json` (exit 0 = ок, 1 = блок) |
| `scripts/validate_data.py` | Целостность `data/*.csv` (схема, дубли ключей, даты, URL); `--files <...> --json` (exit 0 = ок, 1 = ошибки) |
| `scripts/score_resume.py` | Скоринг резюме по требованиям эталонных вакансий; `--resume-text <путь> [--before <путь>] --json` (эталон `data/golden_vacancies.json`) |
| `data/state.json` | Реестр обработанных ID вакансий (инкрементальный обход). **Персональный** — шаблон: `data/state.example.json` |
| `data/golden_vacancies.json` | Эталонные вакансии для `score_resume.py`. **Персональный** — шаблон: `data/golden_vacancies.example.json` |
| `.opencode/opencode.json` | Конфиг оркестратора (permissions) — локальный, без секретов |
| `.opencode/agents/{hh-scraper,resume-critic}.md` | Субагенты: батчевый парсинг вакансий / read-only ревью резюме |
| `.opencode/commands/{hh-init,hh-cycle,hh-check,hh-apply}.md` | Slash-команды opencode: инициализация / цикл / проверка откликов / отклики |
| `.opencode/plugins/hh-guardrails.ts` | Плагин guardrails: `tool.execute.before` → `guard_check.py` (блок отклика), `tool.execute.after` → `validate_data.py` (предупреждение о схеме CSV) |

## Команды
- `python3 scripts/stats.py [--date YYYY-MM-DD]` — сгенерировать `data/stats.md` из `data/*.csv` (детерминированно; файл не редактировать вручную).
- `python3 scripts/analyze_requirements.py` — динамика требований из `data/vacancies_research.csv` (частоты по слоям, новые по месяцам).
- `python3 scripts/merge_vacancies.py .scratch/vac/*.json` — мерж/дедуп извлечений поиска + флаги KNOWN из CSV.
- `python3 scripts/guard_check.py --vacancy-id <id> --json` — предотклик-проверка (исключённые компании, кулдаун, лимиты); exit 0 = ок, 1 = блок.
- `python3 scripts/validate_data.py --files vacancies.csv applications.csv --json` — целостность `data/*.csv`; exit 0 = ок, 1 = ошибки.
- `python3 scripts/score_resume.py --resume-text <путь> [--before <путь>] --json` — скоринг резюме по требованиям эталонных вакансий.
- `python3 scripts/pipeline.py --resume both --json` — шаг 2: триаж поиска + пул в `data/vacancies.csv` + очередь `fetch_queue` → `.scratch/vac/triage_{resume}.json` (без браузера).
- `python3 scripts/fetch_hh.py --queue .scratch/vac/triage_r1.json --json` — HTTP-сбор деталей по очереди (капча → exit 2 → решить вручную через VNC и повторить).
- `python3 scripts/apply_triage.py --resume R1 --json` — фаза пул; `--classified PATH` — фаза research по классификации LLM.
- `python3 scripts/sync_negotiations.py --files .scratch/vac/negotiations_p*.json --json` — шаг 1: синхронизация статусов откликов (forward-only).
- `python3 scripts/record_apply.py --vacancy-id <id> --resume R1 --json` — фиксация отклика (guard → applications → vacancies).
- Тесты: `python3 scripts/test_storage.py`, `python3 scripts/test_hh_text.py`, `python3 scripts/test_triage.py`, `python3 scripts/test_sync_negotiations.py`, `python3 scripts/test_record_apply.py`, `python3 scripts/test_pipeline.py`.
- Playwright MCP: `scripts/extract_search.js`, `scripts/extract_vacancy.js` (через `page.evaluate`), `scripts/batch_extract.js` (через `run_code_unsafe`, заполнить `IDS`), `scripts/extract_negotiations.js` (лента negotiations).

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
- Юниты: `~/.config/systemd/user/{xvfb,x11vnc}.service`
- Лог Remmina: `/tmp/remmina_log_file.log`

## Инфраструктура: Playwright MCP + VNC (headed-браузер на виртуальном дисплее)

### Архитектура
```
Playwright MCP (headed chromium)
   └─ DISPLAY=:99  (Xvfb, 1920x1080x24)
        └─ x11vnc  (localhost:5901, только 127.0.0.1/[::1])
             └─ Remmina (профиль «Playwright VNC (:99)», VNC 3.8)
```
Цель — при появлении капчи решить её вручную, глядя на браузер в окне Remmina.

### Компоненты
| Компонент | Детали |
|---|---|
| Xvfb | `:99`, 1920×1080×24, systemd user-юнит `xvfb.service` |
| x11vnc | `localhost:5901`, systemd user-юнит `x11vnc.service`, пароль `~/.vnc/passwd` |
| Remmina | профиль `~/.local/share/remmina/playwright-vnc.remmina` (`protocol=VNC`, `server=127.0.0.1:5901`); пароль в keyring |
| Playwright MCP | `@playwright/mcp`, headed, `--user-data-dir /home/ayaal/.pw-mcp-profile`, `DISPLAY=:99` |
| Конфиг opencode | `~/.config/opencode/opencode.jsonc` → `mcp.playwright` |

### Эксплуатация
1. **Открыть Remmina** → двойной клик по профилю **«Playwright VNC (:99)»** (пароль из keyring, вводить не надо).
2. В агенте просить открыть/действовать на сайтах через Playwright MCP.
3. Если выпрыгнет капча — кликнуть «Я не робот» прямо в окне Remmina; сессия сохранится в профиле.
- Статический residential-IP + персистентный профиль + залогиненный аккаунт закрепляют доверие — повторные сессии проходят без капчи.
- Профиль `~/.pw-mcp-profile` **не удалять** (логин hh.ru + Google).
- Диагностика/восстановление окружения — скилл `hh-infra`.

## Правила перформанса (дисциплина контекста, 23.12.2026)
Причина: 22.12 — 1857 LLM-вызовов, 70 компакций, ~9 МБ снапшотов; снапшот hh.ru 32–51 КБ ≈ 9–14k токенов.
- **Полные снапшоты страницы запрещены** (`browser_snapshot` без target): только `page.evaluate` с компактным JSON (<2 КБ) или точечный снапшот (`target=<селектор>`).
- **Большой вывод — в файл, не в контекст**: MCP-инструменты с параметром `filename` (evaluate, screenshot, network); файлы читать с limit/offset только по необходимости.
- **Консольные логи не читать** (`.playwright-mcp/`) — только при отладке ошибок.
- **HTTP-first:** ЧТЕНИЕ данных hh.ru — через `scripts/fetch_hh.py` / `pipeline.py` (без браузера); браузер — только для МУТАЦИЙ: отклик, поднятие резюме, чаты, капча.
- **Батч-скрипты** (run_code_unsafe, code = содержимое файла; батчи ≤5, MCP-таймаут ~30 с):
  - `scripts/read_chats.js` — чтение чатов (последние 8 сообщений + quick-replies);
  - `scripts/apply_vacancy.js` — отклик (guard_check → скрипт → record_apply; screening-вопросы НЕ заполняет);
  - `scripts/boost_resumes.js` — поднятие резюме (платные диалоги НЕ подтверждает).
- **Делегирование:** батчевый парсинг вакансий — только `@hh-scraper` (пачки `research.batch_size`); независимое ревью резюме — `@resume-critic`; оркестратор работает с агрегированным JSON.
- **State-карта** `.scratch/state_card.md` (≤1 КБ): текущий цикл, ключевые ID, кулдауны, ожидающие. Обновлять в начале/конце цикла; в начале сессии читать её вместо журналов целиком.
- **Противокомпакция:** не повторять уже прочитанные данные в ответах; сводки — в несколько строк.
