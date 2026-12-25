# Этап 8: Мульти-сурсность — GetMatch

> Статус: готово · Оценка: 1–2 нед. · Зависимости: этап 7 (паттерн адаптера уже есть)
> Источник: `product_plan.md` §7.5.3

## Цель

GetMatch как третий источник: поиск, детали, отклики, статусы — через адаптер JobSource.

## Задачи
- [x] Способ доступа: публичный API `GET https://getmatch.ru/api/offers` (без auth/антибота), пагинация `limit=100&offset=N`, `meta.total`; free-text `q` отсутствует → pre-filter по ключевым словам на клиенте. Подтверждено live (total≈629, offset уважается).
- [x] Адаптер `core/sources/getmatch.py` (один файл, паттерн `habr.py`): `search` (полный набор офферов с кэшем, pre-filter strong+medium, fallback на все, cap `getmatch.max_results`), `fetch_details` (local lookup из кэша). `apply`/`sync_statuses`/`resume_*` — не поддерживаются (capabilities=false).
- [x] Маппинг полей в общую схему (`SEARCH_FIELDS`/`DETAIL_FIELDS`); ключ `(source, id)`, `source="getmatch"`; скрытая компания/зарплата → `""`/`«не указана»`; `remote` из `location_requirements.format`; `req` = `html_to_lines(offer_description)` (обрезка 4000).
- [x] Ручной режим для неподдерживаемых возможностей: `apply` → `manual=true` (guard + фиксация в БД, без `source.apply`) — как habr; цикл не блокируется.
- [x] Конфиг: секция `getmatch` (fallback на `fetch`): `timeout`, `delay_min/max`, `batch_limit`, `max_results=200`; retry на 429/5xx, `CaptchaError` на маркере капчи.
- [x] UI: бейдж источника (`badge-info`), фильтр «Источник» (getmatch), ручной отклик в карточке, `SOURCE_OPTIONS` в настройках; метрики по источникам — динамически (`Object.keys(by_source)`).
- [x] Тесты: `tests/test_sources.py` (search prefilter/fallback/pagination/cap, fetch_details fields/hidden salary/office, captcha, retry 503, batch limit, empty, apply not supported) + `tests/test_hh_gateway.py` (`build_source`/`build_sources` с getmatch). MockTransport — CI без live-API.

## Критерии приёмки
- [x] Цикл по getmatch параллельно с hh.ru и habr: `build_sources` → `runner.run_cycle(sources)` → `run_cycle` итерирует все источники (`for src in sources`), `by_source`-метрики. Проверено gateway-тестами (`build_sources_all_three_enabled`).
- [x] Единый топ-10 по трём источникам: `pick(resume, top, store)` по общему пулу (source-agnostic); метрики по источникам в `report.resumes[*].by_source`.
- [x] Smoke-тест зелёный: юнит/интеграционные тесты адаптера (MockTransport) + полный прогон backend (ruff/mypy/lint-imports/pytest) и frontend (typecheck/lint/test/build) — все зелёные.

## Риски и заметки
- ToS/антибот getmatch: публичный API без auth; низкая частота, лимиты/задержки на источник (`getmatch.*`, fallback `fetch.*`), UA-ротация.
- Редизайн/смена API ломает адаптер: тесты на фикстурах + `CaptchaError`/`SourceError` пробрасываются в цикл (стоп с алертом `on_step("error")`).
- Отсутствует free-text поиск API: pre-filter по `triage.keywords[slot]` (strong+medium) по `position+skills+description`; при нуле совпадений — все офферы (не блокируем).
- `page`/`per_page` в `search` — формальность: полный набор отдаётся одним вызовом, жёсткий cap — `getmatch.max_results`.
