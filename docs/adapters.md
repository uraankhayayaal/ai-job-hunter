# Адаптеры источников вакансий (JobSource)

Публичные доки для авторов сторонних адаптеров. Ядро SaaS (и личный пайплайн)
работает с источниками вакансий через абстракцию `JobSource`
(`core/sources/base.py`) и реестр (`core/sources/registry.py`). Встроенные
адаптеры — `hh`, `habr`, `getmatch`, `manual`; новый источник добавляется как
плагин **без изменения ядра**.

Связанные доки: мульти-сурсность — `docs/architecture.md` §7 и §15; разведка
конкретных источников — `docs/sources/habr.md`, `docs/sources/getmatch.md`.

## Обзор

- `JobSource` — ABC-контракт источника: обязательны `search` и
  `fetch_details`; опциональны `apply`, `sync_statuses`, `resume_*`, `boost`,
  `chats` (по умолчанию бросают `SourceNotSupported` → цикл переходит в ручной
  режим и не блокируется).
- Реестр — процессный словарь `name → (класс, api_version)`. Фабрика
  `get_source(name, **config)` инстанцирует адаптер по имени.
- Саморегистрация — декоратор `@register_source("name")` над классом.
- Версионирование контракта — `api_version` (см. ниже).
- Данные — устойчивая схема полей (source-agnostic), см. «Схема данных».

## Быстрый старт: минимальный адаптер

Минимальный адаптер реализует только `search` и `fetch_details` (остальное —
ручной режим). Пример (псевдо-источник `acme`):

```python
# mypackage/acme_source.py
from __future__ import annotations

import random
import time
from collections.abc import Callable

import httpx

from core.sources.base import JobSource
from core.sources.registry import register_source


@register_source("acme")
class AcmeSource(JobSource):
    """Адаптер acme.example: поиск + детали по публичному API."""

    name = "acme"

    def __init__(self, config: dict | None = None,
                 base_url: str = "https://acme.example",
                 transport: httpx.BaseTransport | None = None,
                 sleep_fn: Callable[[float], None] = time.sleep,
                 rng: random.Random | None = None) -> None:
        self._config = config or {}
        self._base_url = base_url.rstrip("/")
        self._transport = transport
        self._sleep = sleep_fn
        self._rng = rng or random.Random()

    @property
    def capabilities(self) -> dict[str, bool]:
        return {
            "search": True,
            "fetch_details": True,
            "apply": False,
            "sync_statuses": False,
            "boost": False,
            "chats": False,
            "resume": False,
        }

    def search(self, resume_slot: str, page: int = 0, per_page: int = 50,
               **kw: object) -> list[dict]:
        # вернуть список search-item общей схемы (см. «Схема данных»)
        ...

    def fetch_details(self, ids: list[str]) -> list[dict]:
        # вернуть список detail-объектов общей схемы
        ...
```

После этого `get_source("acme", config=CFG)` вернёт экземпляр `AcmeSource`, а
`list_sources()` покажет его в discovery. Ядро не правится.

> Импорт `register_source` — из `core.sources.registry` (встроенные адаптеры)
> или из `core.sources` (сторонние плагины, публичный API). Оба эквивалентны.

## Контракт JobSource

| Член | Тип | Обязательность | Назначение |
|---|---|---|---|
| `name` | `str` | да | Имя источника (ключ в реестре и в колонке `source` БД). |
| `api_version` | `str` | нет (дефолт `"1"`) | Версия контракта, которую реализует адаптер. |
| `capabilities` | `property → dict[str, bool]` | да | Поддерживаемые возможности (см. ниже). |
| `search(resume_slot, page=0, per_page=50, **kw)` | метод | да | Поиск вакансий по резюме-слоту → список search-item. |
| `fetch_details(ids)` | метод | да | Детали по ID → список detail-объектов. |
| `apply(vacancy_id, resume_slot, letter="", **kw)` | метод | нет | Отклик на вакансию. |
| `sync_statuses(**kw)` | метод | нет | Синхронизация статусов откликов (переговоры). |
| `resume_text(resume_slot)` | метод | нет | Текст резюме для слота. |
| `resume_title(resume_slot)` | метод | нет | Название резюме для слота. |
| `resume_hash(resume_slot)` | метод | нет | Hash резюме (hh.ru) для слота. |
| `boost(resume_slots)` | метод | нет | Поднятие резюме. |
| `chats(ids)` | метод | нет | Чаты по вакансиям. |

Опциональные методы по умолчанию бросают `SourceNotSupported` — переопределяйте
только те, что реально поддерживаете, и честно отражайте это в
`capabilities`.

### Возможности (capabilities)

Ключи `capabilities` (все `bool`):

- `search` — поиск вакансий (обязательная для полезного адаптера).
- `fetch_details` — извлечение деталей (обязательная для полезного адаптера).
- `apply` — автоматический отклик.
- `sync_statuses` — статусы откликов/переговоров.
- `boost` — поднятие резюме.
- `chats` — чаты по вакансиям.
- `resume` — доступ к резюме (текст/название/hash).

Ядро читает `capabilities` для discovery (`list_sources(with_capabilities=True)`)
и для решения, переводить ли цикл в ручной режим.

## Схема данных

Item поиска и detail вакансии используют устойчивые поля (совместимы с
`details_{resume}_*.json`, которые читает `apply_triage`):

- **search item** (`SEARCH_FIELDS`): `{id, source, company, title, url, salary}`
- **detail** (`DETAIL_FIELDS`): `{id, source, company, title, url, salary, loc,
  cond, remote, req, resp, offer, skills}`

Обязательные в обоих: `id`, `source`, `company`, `title`, `url`, `salary`.
`source` — имя вашего адаптера (заполните явно, чтобы ключ `(source, id)` в БД
был корректен). `salary` — строка как есть («не указана» — нормально).
`fit_score` и 3 слоя требований (`req_common`/`req_key`/`req_niche`) —
**source-agnostic**: их заполняет классификатор LLM, не источник.

## Регистрация

Декоратор `register_source(name, api_version=None)`:

```python
from core.sources import register_source   # публичный API для сторонних плагинов

@register_source("acme")                    # api_version берётся из класса (дефолт "1")
class AcmeSource(JobSource):
    ...
```

Правила:

- `name` нормализуется (`strip().lower()`); пустое имя → `SourceError`.
- Класс должен наследовать `JobSource`, иначе → `SourceError`.
- Повторная регистрация того же имени — перезапись (последний выигрывает).
- `api_version` аргумента декоратора имеет приоритет над
  `cls.api_version`; если оба не заданы — `SOURCE_API_VERSION`.

Встроенные адаптеры саморегистрируются при импорте модуля;
`core/sources/__init__.py` импортирует их (триггер саморегистрации). Сторонний
плагин регистрируется при импорте своего модуля — убедитесь, что модуль
импортируется до вызова `get_source`/`list_sources` (например, в точке входа
или через `entry_points`).

## Версионирование контракта

- `SOURCE_API_VERSION` — текущая версия контракта, которую ядро исполняет
  (сейчас `"1"`).
- `SUPPORTED_API_VERSIONS` — множество версий, которые ядро исполняет
  (сейчас `{"1"}`).
- `JobSource.api_version` — версия, которую реализует адаптер (дефолт `"1"`).

Поведение:

- **Регистрация ленивая:** адаптер с любой версией попадает в реестр и виден в
  `list_sources()` (с флагом `supported`).
- **Инстанциация строгая:** `get_source` для адаптера с версией, не входящей в
  `SUPPORTED_API_VERSIONS`, бросает `SourceVersionError` (наследник
  `SourceError`). Ядро не исполняет неизвестный контракт, но discovery его не
  скрывает.

Это позволяет выпускать адаптеры «вперёд» (с новой версией) без поломки ядра:
они видны, но не исполняются, пока ядро не объявит поддержку версии.

## Конфигурация и антибот

Конструктор адаптера принимает `config: dict | None` (тот же словарь, что и у
встроенных: секции `fetch`, `triage`, `<source>`). Типовые ключи:

- `config.fetch.timeout` / `config.<source>.timeout` — таймаут HTTP.
- `config.fetch.delay_min` / `delay_max` — задержки между запросами (антибот).
- `config.fetch.batch_limit` — лимит деталей за прогон.
- `config.triage.keywords.<SLOT>.{strong,medium}` — ключевые слова поиска.

Для тестируемости и контроля антибота конструкторы принимают injectable:

- `transport: httpx.BaseTransport | None` — подменяемый транспорт (тесты —
  `MockTransport`).
- `sleep_fn: Callable[[float], None]` — функция сна (тесты — no-op).
- `rng: random.Random | None` — генератор случайных (тесты — детерминированный).

Рекомендации по антиботу:

- Делайте задержки `delay_min..delay_max` между запросами деталей.
- Вращайте User-Agent (см. `UA_LIST` в `habr.py`/`getmatch.py`).
- Повторяйте запросы с бэкоффом на `429/5xx` (см. `RETRY_STATUSES`).
- Не перекашивайте пул: ограничивайте результат `max_results`.

## Ошибки и ручной режим

Иерархия исключений (`core/sources/base.py`):

- `SourceError` — базовая ошибка источника (сеть, HTTP, парсинг).
- `SourceNotSupported(SourceError)` — возможность не поддерживается → ручной
  режим.
- `CaptchaError(SourceError)` — капча: нужен ручной ввод (VNC/noVNC), затем
  retry; глобальный блок сессии (job → `needs_captcha`).
- `SourceVersionError(SourceError)` — версия контракта не поддерживается ядром
  (бросает `get_source`, не адаптер).

Бросайте `SourceError` для recoverable-сбоев парсинга/сети, `CaptchaError` —
при капче, `SourceNotSupported` — в опциональных методах, которые не
реализуете.

## Тесты

Тестируйте адаптер без сети и браузера:

- Подменяйте `transport` на `httpx.MockTransport` (детерминированные ответы).
- Подменяйте `sleep_fn` на no-op, `rng` на `random.Random(0)`.
- Проверяйте: схему полей search/detail, `capabilities`, ошибки (капча,
  неподдерживаемая возможность), пагинацию, антибот-задержки (через
  детерминированный `rng`/`sleep_fn`).

Пример каркаса:

```python
def test_search_schema():
    transport = httpx.MockTransport(handler)
    src = AcmeSource(config=CFG, transport=transport, sleep_fn=lambda s: None,
                     rng=random.Random(0))
    items = src.search("R1", page=0, per_page=50)
    assert items and all(set(SEARCH_FIELDS) <= set(i) for i in items)
```

## Discovery

`list_sources()` возвращает список `{name, api_version, supported}` (отсортировано
по имени); `list_sources(with_capabilities=True)` добавляет `capabilities`
(через no-arg-инстанцирование; сбой конструктора → `None`). Используйте для
аудита подключённых источников и их возможностей.

## ToS / юридические замечания

Перед подключением нового источника проверьте его пользовательское соглашение
и условия использования (скрейпинг, частота запросов, коммерческое
использование). Соблюдайте `robots.txt` и rate-limit источника. Для источников
с капчей/антиботом предусмотрите ручной режим и `CaptchaError`.
