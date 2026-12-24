"""HH Gateway: подключение hh.ru (промежуточный вариант — общий браузер).

Промежуточный вариант: сессия hh.ru живёт в общем CDP-браузере (единый
контекст, один профиль); per-user данные — hash/заголовок резюме на слот
(таблица `resumes`). Контекст на пользователя (собственная сессия) — этап 4:
контракт API и runner не меняются, меняется только источник сессии/контекста
(этот модуль).

Модуль — шов для этапа 4: `build_source_kwargs` возвращает kwargs для
`get_source("hh", **kwargs)`. При замене на per-user контекст меняется только
эта функция; эндпоинты и вызов в runner остаются прежними.

Секреты (cookies hh.ru) не хранятся в БД — они в профиле общего браузера
(см. docs/architecture.md).
"""
from __future__ import annotations

import logging
from typing import Any

import httpx

from backend.app.config import Settings
from core.storage.sql import SqlStorage

logger = logging.getLogger(__name__)

MODE_SHARED_BROWSER = "shared_browser"


# ------------------------------------------------------------- маппинг резюме
def load_resumes_mapping(storage: SqlStorage) -> dict[str, dict]:
    """{slot: {text, title, hash}} из сохранённых слотов (для HHSource).

    Включаются только слоты с непустым resume_hash (подключены к hh.ru).
    Ключи — в верхнем регистре (R1/R2), как ожидает HHSource.
    """
    out: dict[str, dict] = {}
    for slot, rec in storage.load_resumes().items():
        h = str(rec.get("resume_hash") or "").strip()
        if not h:
            continue
        out[slot.strip().upper()] = {
            "text": str(rec.get("text") or ""),
            "title": str(rec.get("title") or ""),
            "hash": h,
        }
    return out


def build_source_kwargs(storage: SqlStorage, settings: Settings) -> dict[str, Any]:
    """Kwargs для `get_source("hh", **kwargs)` — шов для этапа 4.

    Промежуточный вариант: resumes (per-user hash) + общий CDP-браузер.
    Этап 4: per-user контекст/сессия (контракт не меняется).
    """
    return {
        "resumes": load_resumes_mapping(storage),
        "cdp_url": settings.browser_cdp_url,
    }


# ------------------------------------------------------------- построение источника
def load_process_config() -> dict:
    """Общий config.json (кулдауны/лимиты) — тот же источник, что Workspace.config.

    Конфиг процесса общий (не per-user): кулдаун повторного отклика, лимиты.
    Читается из корня репозитория (Workspace без db_url, CSV-режим).
    """
    from core.workspace import Workspace

    ws = Workspace(user_id=0)
    try:
        return ws.config
    finally:
        ws.close()


def build_source(storage: SqlStorage, settings: Settings, config: dict | None = None) -> Any:
    """HHSource для пользователя (resumes + cdp_url + config). Шов для этапа 4.

    Единая точка построения источника (runner и apply-эндпоинт). Этап 4:
    per-user контекст/сессия (контракт не меняется).
    """
    from core.sources import get_source

    if config is None:
        config = load_process_config()
    return get_source("hh", config=config, **build_source_kwargs(storage, settings))


# ------------------------------------------------------------- статус CDP
def cdp_status(
    settings: Settings,
    timeout: float = 5.0,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """Доступность общего CDP-браузера. {reachable, version, error}.

    Лёгкая проверка: GET {cdp_url}/json/version (тот же endpoint, что healthcheck
    browser-сервиса). Любое исключение = недоступен.
    """
    url = f"{settings.browser_cdp_url.rstrip('/')}/json/version"
    try:
        with httpx.Client(timeout=timeout, transport=transport) as client:
            r = client.get(url)
        if r.status_code != 200:
            return {"reachable": False, "version": None, "error": f"HTTP {r.status_code}"}
        data = r.json()
        return {"reachable": True, "version": data.get("Browser"), "error": None}
    except Exception as e:  # noqa: BLE001 — любой сбой = недоступен
        return {"reachable": False, "version": None, "error": str(e)}


# ------------------------------------------------------------- вид для API
def public_view(
    storage: SqlStorage,
    settings: Settings,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """Статус подключения (без секретов): слоты, режим, CDP."""
    mapping = load_resumes_mapping(storage)
    return {
        "connected": bool(mapping),
        "mode": MODE_SHARED_BROWSER,
        "slots": {
            slot: {"has_hash": True, "title": m.get("title", "")}
            for slot, m in sorted(mapping.items())
        },
        "cdp": cdp_status(settings, transport=transport),
    }


def test_connection(
    storage: SqlStorage,
    settings: Settings,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """Тест подключения: CDP доступен + есть хотя бы один слот с hash."""
    cdp = cdp_status(settings, transport=transport)
    mapping = load_resumes_mapping(storage)
    errors: list[str] = []
    if not cdp["reachable"]:
        errors.append(f"CDP-браузер недоступен: {cdp['error']}")
    if not mapping:
        errors.append("нет слотов резюме с hash (POST /hh/connection)")
    return {
        "ok": not errors,
        "mode": MODE_SHARED_BROWSER,
        "cdp": cdp,
        "slots": sorted(mapping.keys()),
        "errors": errors,
    }
