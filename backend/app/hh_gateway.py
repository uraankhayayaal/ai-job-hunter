"""HH Gateway: подключение hh.ru (общий браузер / пул контекстов на пользователя).

Два режима (переключаются `BROWSER_POOL_ENABLED`):

- `shared_browser` (промежуточный): сессия hh.ru живёт в общем CDP-браузере
  (единый контекст, один профиль); per-user данные — hash/заголовок резюме на
  слот (таблица `resumes`).
- `per_user_context` (этап 4): изолированный Playwright-контекст на
  пользователя в том же CDP-браузере (BrowserPool, core/browser/pool.py) +
  персистентный storage_state на диске.

Контракт API и runner не меняются: меняется только `build_source_kwargs`
(kwargs для `get_source("hh", **kwargs)`) — эндпоинты и вызов в runner
остаются прежними.

Секреты (cookies hh.ru) не хранятся в БД: общий режим — в профиле браузера;
pool-режим — в storage_state-файлах (см. docs/architecture.md).
"""
from __future__ import annotations

import logging
from typing import Any

import httpx

from backend.app.config import Settings
from core.models import DEFAULT_SOURCE
from core.storage.sql import SqlStorage

logger = logging.getLogger(__name__)

MODE_SHARED_BROWSER = "shared_browser"
MODE_PER_USER_CONTEXT = "per_user_context"

_pool_cache: dict[tuple[str, str], Any] = {}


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


def get_pool(settings: Settings) -> Any:
    """Ленивый singleton BrowserPool на процесс api (по cdp_url + state_dir).

    Пул loop-независим (см. core/browser/pool.py): один экземпляр безопасен
    для всех потоков (job-worker / threadpool FastAPI).
    """
    from core.browser import BrowserPool

    key = (settings.browser_cdp_url, str(settings.browser_state_dir))
    pool = _pool_cache.get(key)
    if pool is None:
        pool = BrowserPool(
            cdp_url=settings.browser_cdp_url,
            state_dir=settings.browser_state_dir,
            max_active=settings.browser_pool_max_active,
            idle_timeout=settings.browser_pool_idle_timeout_minutes * 60.0,
        )
        _pool_cache[key] = pool
    return pool


def build_source_kwargs(storage: SqlStorage, settings: Settings) -> dict[str, Any]:
    """Kwargs для `get_source("hh", **kwargs)` — шов для этапа 4.

    shared_browser: resumes (per-user hash) + общий CDP-браузер.
    per_user_context (этап 4, BROWSER_POOL_ENABLED): + pool и user_id —
    мутации идут в изолированном контексте пользователя.
    """
    kwargs: dict[str, Any] = {
        "resumes": load_resumes_mapping(storage),
        "cdp_url": settings.browser_cdp_url,
    }
    if settings.browser_pool_enabled:
        kwargs["pool"] = get_pool(settings)
        kwargs["user_id"] = storage.user_id
    return kwargs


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


def build_source(
    storage: SqlStorage,
    settings: Settings,
    config: dict | None = None,
    name: str = DEFAULT_SOURCE,
) -> Any:
    """Источник для пользователя. Шов для этапа 4.

    `hh` — HHSource (resumes + cdp_url + config); `habr` — HabrSource (config);
    `getmatch` — GetMatchSource (config).
    Единая точка построения источника (runner и apply-эндпоинт). Этап 4:
    per-user контекст/сессия (контракт не меняется).
    """
    from core.sources import get_source

    if config is None:
        config = load_process_config()
    if name.strip().lower() == "hh":
        return get_source("hh", config=config, **build_source_kwargs(storage, settings))
    return get_source(name, config=config)


def build_sources(
    storage: SqlStorage, settings: Settings, config: dict | None = None
) -> list[Any]:
    """Активные источники пользователя (user_settings.sources).

    Значение по умолчанию: hh включён, habr/getmatch выключены;
    пустой/отсутствующий sources -> только hh. Все источники выключены ->
    только hh (цикл не останавливается). Порядок: hh, habr, getmatch.
    """
    if config is None:
        config = load_process_config()
    enabled = storage.load_user_settings().get("sources") or {}
    names = [n for n in ("hh", "habr", "getmatch") if bool(enabled.get(n, n == DEFAULT_SOURCE))]
    if not names:
        names = [DEFAULT_SOURCE]
    return [build_source(storage, settings, config=config, name=n) for n in names]


def browser_mode(settings: Settings) -> str:
    """Режим браузера: общий (промежуточный) или пул контекстов (этап 4)."""
    return MODE_PER_USER_CONTEXT if settings.browser_pool_enabled else MODE_SHARED_BROWSER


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
        "mode": browser_mode(settings),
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
        "mode": browser_mode(settings),
        "cdp": cdp,
        "slots": sorted(mapping.keys()),
        "errors": errors,
    }
