"""Реестр источников вакансий (JobSource): регистрация, версионирование, фабрика.

Плагинная фреймворк (этап 9): сторонний адаптер регистрируется декоратором
`@register_source("name")` и становится доступен через `get_source(name, ...)`.
Версия контракта — `SOURCE_API_VERSION` (интерфейс JobSource + схема
SEARCH_FIELDS/DETAIL_FIELDS + capabilities). Адаптер объявляет `api_version`
(атрибут класса или аргумент декоратора; по умолчанию текущая версия).

Несовместимая версия (вне `SUPPORTED_API_VERSIONS`) регистрируется без ошибки
(адаптер виден в `list_sources` с `supported=False`), но `get_source` бросает
`SourceVersionError` — ядро не инстанцирует неподдерживаемый адаптер.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from core.sources.base import JobSource, SourceError

# Версия контракта JobSource (интерфейс + схема + capabilities).
SOURCE_API_VERSION = "1"
# Версии контракта, которые ядро умеет исполнять.
SUPPORTED_API_VERSIONS: frozenset[str] = frozenset({SOURCE_API_VERSION})


class SourceVersionError(SourceError):
    """Адаптер зарегистрирован, но его api_version не поддерживается ядром."""


@dataclass(frozen=True)
class SourceRegistration:
    """Запись реестра: нормализованное имя -> класс + версия контракта."""

    name: str
    cls: type[JobSource]
    api_version: str

    @property
    def supported(self) -> bool:
        return self.api_version in SUPPORTED_API_VERSIONS


_REGISTRY: dict[str, SourceRegistration] = {}


def register_source(name: str, api_version: str | None = None):
    """Декоратор регистрации адаптера JobSource в реестре.

    `name` — ключ источника (нормализуется: strip+lower). `api_version` —
    версия контракта (по умолчанию атрибут класса `api_version`, затем
    `SOURCE_API_VERSION`). Класс должен наследовать `JobSource`. Повторная
    регистрация того же имени перезаписывает запись.
    """

    def deco(cls: type[JobSource]) -> type[JobSource]:
        if not (isinstance(cls, type) and issubclass(cls, JobSource)):
            raise SourceError(f"register_source: {cls!r} не наследует JobSource")
        key = str(name).strip().lower()
        if not key:
            raise SourceError("register_source: пустое имя источника")
        ver = api_version if api_version is not None else getattr(
            cls, "api_version", SOURCE_API_VERSION
        )
        _REGISTRY[key] = SourceRegistration(name=key, cls=cls, api_version=str(ver))
        return cls

    return deco


def get_registered(name: str) -> SourceRegistration | None:
    """Запись реестра по имени (None, если источник не зарегистрирован)."""
    return _REGISTRY.get(str(name).strip().lower())


def list_sources(with_capabilities: bool = False) -> list[dict]:
    """Список зарегистрированных источников (отсортирован по имени).

    Каждая запись: `{name, api_version, supported}`. `with_capabilities` —
    дополнительно `capabilities` (экземпляр строится без аргументов; сбой
    конструктора -> `capabilities=None`, discovery не роняется).
    """
    out: list[dict] = []
    for key in sorted(_REGISTRY):
        reg = _REGISTRY[key]
        entry: dict[str, Any] = {
            "name": key,
            "api_version": reg.api_version,
            "supported": reg.supported,
        }
        if with_capabilities:
            try:
                entry["capabilities"] = reg.cls().capabilities
            except Exception:  # noqa: BLE001 - discovery не падает на конструкторе
                entry["capabilities"] = None
        out.append(entry)
    return out


def get_source(name: str, **config: Any) -> JobSource:
    """Фабрика источников: `name` -> экземпляр JobSource (из реестра).

    Неизвестное имя -> `SourceError`. Зарегистрированный, но неподдерживаемый
    (`api_version` вне `SUPPORTED_API_VERSIONS`) -> `SourceVersionError`.
    `**config` пробрасывается в конструктор адаптера.
    """
    key = str(name).strip().lower()
    reg = _REGISTRY.get(key)
    if reg is None:
        raise SourceError(f"неизвестный источник: {name!r}")
    if not reg.supported:
        raise SourceVersionError(
            f"источник {key!r}: api_version={reg.api_version!r} не поддерживается "
            f"(поддерживаются: {sorted(SUPPORTED_API_VERSIONS)})"
        )
    return reg.cls(**config)
