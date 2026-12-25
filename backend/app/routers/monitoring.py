"""REST API: публичный мониторинг (этап 9, секция 3).

Без авторизации: статус системы (БД + браузер CDP + пул), сводка метрик
(капчи/ошибки источников/джобы) и лента событий. Данные — из system_events
через core.metrics.MetricsStore; здоровье браузера — CDP /json/version.
"""
from __future__ import annotations

import time
from datetime import UTC, datetime

import httpx
from fastapi import APIRouter, Query

from backend.app.config import get_settings
from backend.app.db import check_database, get_engine
from core.metrics import MetricsStore

router = APIRouter(prefix="/monitoring", tags=["monitoring"])

# Момент старта процесса — для uptime.
_START_TIME = time.time()

_CDP_TIMEOUT_S = 2.0


def _cdp_reachable(cdp_url: str) -> bool:
    """CDP /json/version: браузер отвечает по HTTP."""
    url = cdp_url.rstrip("/") + "/json/version"
    try:
        resp = httpx.get(url, timeout=_CDP_TIMEOUT_S)
        return resp.status_code == 200
    except Exception:  # noqa: BLE001 — любой сбой сети = недоступен
        return False


def _browser_status(settings) -> dict:
    """Состояние браузера: CDP-доступность + статистика пула (если включён)."""
    cdp_url = settings.browser_cdp_url
    reachable = _cdp_reachable(cdp_url)
    out: dict = {
        "cdp_url": cdp_url,
        "reachable": reachable,
        "pool_enabled": settings.browser_pool_enabled,
    }
    if settings.browser_pool_enabled:
        from backend.app.hh_gateway import get_pool

        pool = get_pool(settings)
        out["pool"] = pool.stats()
    return out


@router.get("/status")
def status() -> dict:
    settings = get_settings()
    db_ok = check_database()
    browser = _browser_status(settings)
    healthy = db_ok and browser["reachable"]
    return {
        "status": "ok" if healthy else "degraded",
        "database": db_ok,
        "browser": browser,
        "alerts_enabled": settings.alerts_enabled,
        "uptime_s": round(time.time() - _START_TIME, 1),
        "checked_at": datetime.now(UTC).isoformat(),
    }


@router.get("/metrics")
def metrics(window_minutes: int = Query(60, ge=1, le=1440)) -> dict:
    store = MetricsStore(get_engine())
    return store.summary(window_minutes=window_minutes)


@router.get("/events")
def events(limit: int = Query(50, ge=1, le=500)) -> dict:
    store = MetricsStore(get_engine())
    return {"items": store.recent(limit=limit), "total": limit}
