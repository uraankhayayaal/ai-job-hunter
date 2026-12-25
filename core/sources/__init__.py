"""Источники вакансий (JobSource, мульти-сурсность).

Общая схема: колонка `source`, ключ `(source, id)`; fit_score и 3 слоя
требований — source-agnostic. `hh` — первый адаптер (fetch + CDP +
negotiations); `habr` — HTML-адаптер; `getmatch` — JSON-API адаптер;
`manual` — ручной режим для неподдерживаемых возможностей.
"""
from typing import Any

from core.sources.base import (
    DEFAULT_SOURCE,
    DETAIL_FIELDS,
    SEARCH_FIELDS,
    JobSource,
    SourceError,
    SourceNotSupported,
)
from core.sources.getmatch import GetMatchSource
from core.sources.habr import HabrSource
from core.sources.hh import HHSource
from core.sources.manual import ManualSource

__all__ = [
    "DEFAULT_SOURCE", "SEARCH_FIELDS", "DETAIL_FIELDS",
    "JobSource", "SourceError", "SourceNotSupported",
    "GetMatchSource", "HHSource", "HabrSource", "ManualSource", "get_source",
]


def get_source(name: str, **config: Any) -> JobSource:
    """Фабрика источников: `name` -> экземпляр JobSource.

    `hh`/`"hh"` — HHSource (аргументы config пробрасываются в конструктор);
    `habr` — HabrSource (career.habr.com, HTML-поиск/детали, отклики вручную);
    `getmatch` — GetMatchSource (getmatch.ru, JSON-API поиск/детали, отклики
    вручную); `manual` — ManualSource. Неизвестное имя -> SourceError.
    """
    key = name.strip().lower()
    if key in ("hh", DEFAULT_SOURCE):
        return HHSource(**config)
    if key == "habr":
        return HabrSource(**config)
    if key == "getmatch":
        return GetMatchSource(**config)
    if key == "manual":
        return ManualSource()
    raise SourceError(f"неизвестный источник: {name!r}")
