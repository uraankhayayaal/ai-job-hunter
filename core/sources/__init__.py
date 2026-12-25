"""Источники вакансий (JobSource, мульти-сурсность).

Общая схема: колонка `source`, ключ `(source, id)`; fit_score и 3 слоя
требований — source-agnostic. `hh` — первый адаптер (fetch + CDP +
negotiations); `habr` — HTML-адаптер; `getmatch` — JSON-API адаптер;
`manual` — ручной режим для неподдерживаемых возможностей.

Плагинная фреймворк (этап 9): реестр адаптеров с версионированием контракта
(`core.sources.registry`). Встроенные адаптеры саморегистрируются декоратором
`@register_source`; сторонний адаптер регистрируется так же и становится
доступен через `get_source(name, ...)`. Публичные доки — `docs/adapters.md`.
"""
from core.sources.base import (
    DEFAULT_SOURCE,
    DETAIL_FIELDS,
    SEARCH_FIELDS,
    JobSource,
    SourceError,
    SourceNotSupported,
)

# Импорты встроенных адаптеров: триггерят саморегистрацию (@register_source).
from core.sources.getmatch import GetMatchSource
from core.sources.habr import HabrSource
from core.sources.hh import HHSource
from core.sources.manual import ManualSource
from core.sources.registry import (
    SOURCE_API_VERSION,
    SUPPORTED_API_VERSIONS,
    SourceRegistration,
    SourceVersionError,
    get_registered,
    get_source,
    list_sources,
    register_source,
)

__all__ = [
    "DEFAULT_SOURCE", "SEARCH_FIELDS", "DETAIL_FIELDS",
    "JobSource", "SourceError", "SourceNotSupported",
    "SOURCE_API_VERSION", "SUPPORTED_API_VERSIONS",
    "SourceRegistration", "SourceVersionError",
    "register_source", "get_registered", "list_sources", "get_source",
    "GetMatchSource", "HHSource", "HabrSource", "ManualSource",
]
