"""Тесты плагинной фреймворки (этап 9): реестр источников + версионирование.

Реестр (core.sources.registry): саморегистрация встроенных адаптеров
(@register_source), фабрика get_source через реестр, list_sources (discovery),
версионирование контракта (SOURCE_API_VERSION / SUPPORTED_API_VERSIONS,
SourceVersionError на неподдерживаемой версии), валидация register_source
(наследование JobSource, пустое имя), перезапись при повторной регистрации.
Без сети и браузера.
"""
from __future__ import annotations

import pytest

from core.sources import (
    SOURCE_API_VERSION,
    SUPPORTED_API_VERSIONS,
    SourceError,
    SourceVersionError,
    get_registered,
    get_source,
    list_sources,
    register_source,
)
from core.sources.base import JobSource
from core.sources.registry import _REGISTRY

# --- фикстура: снапшот/восстановление глобального реестра ---------------------

@pytest.fixture
def registry_backup():
    saved = dict(_REGISTRY)
    yield _REGISTRY
    _REGISTRY.clear()
    _REGISTRY.update(saved)


# --- тестовые адаптеры ---------------------------------------------------------

class _TestSource(JobSource):
    """Минимальный адаптер для проверки регистрации."""

    name = "testsrc"

    def __init__(self, config: dict | None = None, **kw: object) -> None:
        self._config = config or {}

    @property
    def capabilities(self) -> dict[str, bool]:
        return {
            "search": True, "fetch_details": False, "apply": False,
            "sync_statuses": False, "boost": False, "chats": False, "resume": False,
        }

    def search(self, resume_slot: str, page: int = 0, per_page: int = 50, **kw: object):
        return []

    def fetch_details(self, ids: list[str]) -> list[dict]:
        return []


class _FutureSource(JobSource):
    """Адаптер с версией контракта, которую ядро не поддерживает."""

    name = "futuresrc"
    api_version = "99"

    @property
    def capabilities(self) -> dict[str, bool]:
        return {
            "search": True, "fetch_details": False, "apply": False,
            "sync_statuses": False, "boost": False, "chats": False, "resume": False,
        }

    def search(self, resume_slot: str, page: int = 0, per_page: int = 50, **kw: object):
        return []

    def fetch_details(self, ids: list[str]) -> list[dict]:
        return []


# --- встроенные адаптеры саморегистрированы ------------------------------------

def test_builtin_sources_registered():
    names = {e["name"] for e in list_sources()}
    assert {"hh", "habr", "getmatch", "manual"} <= names


def test_builtin_sources_supported():
    for entry in list_sources():
        if entry["name"] in {"hh", "habr", "getmatch", "manual"}:
            assert entry["supported"] is True
            assert entry["api_version"] == SOURCE_API_VERSION


def test_source_api_version_in_supported_set():
    assert SOURCE_API_VERSION in SUPPORTED_API_VERSIONS


# --- фабрика get_source через реестр ------------------------------------------

def test_get_source_via_registry_hh():
    from core.sources import HHSource

    assert isinstance(get_source("hh"), HHSource)


def test_get_source_normalizes_name():
    from core.sources import HabrSource

    assert isinstance(get_source("  Habr  "), HabrSource)


def test_get_source_unknown_raises():
    with pytest.raises(SourceError):
        get_source("linkedin")


def test_get_source_passes_config(registry_backup):
    @register_source("cfgsrc")
    class Cfg(_TestSource):
        pass

    src = get_source("cfgsrc", config={"foo": "bar"})
    assert src._config == {"foo": "bar"}


# --- list_sources (discovery) --------------------------------------------------

def test_list_sources_fields():
    entries = list_sources()
    assert entries, "реестр не пуст"
    for e in entries:
        assert set(e) == {"name", "api_version", "supported"}
    # отсортировано по имени
    assert [e["name"] for e in entries] == sorted(e["name"] for e in entries)


def test_list_sources_with_capabilities():
    entries = {e["name"]: e for e in list_sources(with_capabilities=True)}
    assert entries["hh"]["capabilities"]["apply"] is True
    assert entries["manual"]["capabilities"]["search"] is False
    assert entries["habr"]["capabilities"]["fetch_details"] is True


def test_list_sources_capabilities_absent_by_default():
    for e in list_sources():
        assert "capabilities" not in e


# --- get_registered ------------------------------------------------------------

def test_get_registered_known():
    reg = get_registered("hh")
    assert reg is not None
    assert reg.name == "hh"
    assert reg.supported is True


def test_get_registered_unknown():
    assert get_registered("nope") is None


# --- register_source: валидация ------------------------------------------------

def test_register_source_rejects_non_jobsource(registry_backup):
    class NotASource:
        pass

    with pytest.raises(SourceError):
        register_source("bad")(NotASource)  # type: ignore[arg-type]


def test_register_source_rejects_empty_name(registry_backup):
    with pytest.raises(SourceError):
        register_source("   ")(_TestSource)


# --- register_source: сторонний адаптер ----------------------------------------

def test_register_custom_source(registry_backup):
    @register_source("testsrc")
    class Custom(_TestSource):
        pass

    assert get_registered("testsrc") is not None
    src = get_source("testsrc")
    assert isinstance(src, Custom)
    assert src.capabilities["search"] is True


def test_register_custom_source_explicit_version(registry_backup):
    @register_source("ver1", api_version="1")
    class V1(_TestSource):
        pass

    assert get_registered("ver1").api_version == "1"
    assert get_source("ver1") is not None


def test_register_overwrites(registry_backup):
    @register_source("dup")
    class A(_TestSource):
        pass

    @register_source("dup")
    class B(_TestSource):
        pass

    assert isinstance(get_source("dup"), B)
    assert get_registered("dup").cls is B


# --- версионирование: неподдерживаемая версия ----------------------------------

def test_unsupported_version_lists_but_blocks(registry_backup):
    @register_source("futuresrc")
    class Fut(_FutureSource):
        pass

    # виден в discovery, но помечен неподдерживаемым
    entries = {e["name"]: e for e in list_sources()}
    assert entries["futuresrc"]["supported"] is False
    assert entries["futuresrc"]["api_version"] == "99"

    # фабрика бросает SourceVersionError
    with pytest.raises(SourceVersionError):
        get_source("futuresrc")


def test_unsupported_version_via_decorator_arg(registry_backup):
    @register_source("futurearg", api_version="2")
    class FutArg(_TestSource):
        pass

    with pytest.raises(SourceVersionError):
        get_source("futurearg")


def test_source_version_error_is_source_error():
    assert issubclass(SourceVersionError, SourceError)


def test_future_source_capabilities_still_discoverable(registry_backup):
    @register_source("futcaps")
    class FutCaps(_FutureSource):
        pass

    entries = {e["name"]: e for e in list_sources(with_capabilities=True)}
    # capabilities доступны даже для неподдерживаемой версии (discovery)
    assert entries["futcaps"]["capabilities"]["search"] is True
