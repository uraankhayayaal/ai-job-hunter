"""REST API: публичный мониторинг (этап 9, секция 3).

Без авторизации: статус системы (БД + браузер CDP + пул + RAM), сводка метрик
(капчи/ошибки источников/джобы) и лента событий. Данные — из system_events
через core.metrics.MetricsStore; здоровье браузера — CDP /json/version; RAM —
/proc/meminfo (gauge, алерт при превышении порога, этап 4/9).
"""
from __future__ import annotations

import contextlib
import time
from datetime import UTC, datetime
from typing import Any

import httpx
from fastapi import APIRouter, Query, Request

from backend.app.config import get_settings
from backend.app.db import check_database, get_engine
from core.metrics import MetricsStore

router = APIRouter(prefix="/monitoring", tags=["monitoring"])

# Момент старта процесса — для uptime.
_START_TIME = time.time()

_CDP_TIMEOUT_S = 2.0

_PROC_MEMINFO = "/proc/meminfo"


def read_memory_info(meminfo_path: str = _PROC_MEMINFO) -> dict[str, float]:
    """Снять RAM с /proc/meminfo: всего/свободно (кБ) + процент занятости.

    Возвращает {"total_kb", "available_kb", "used_percent"}. used_percent =
    (total - available) / total * 100. MemAvailable — ядро 3.14+; фолбэк —
    MemFree+Buffers+Cached. Ошибка (нет /proc/meminfo, напр. macOS) — нули.
    Путь инжектируется для тестов.
    """
    empty = {"total_kb": 0.0, "available_kb": 0.0, "used_percent": 0.0}
    try:
        values: dict[str, int] = {}
        with open(meminfo_path, encoding="utf-8") as f:
            for line in f:
                key, sep, rest = line.partition(":")
                if not sep:
                    continue
                parts = rest.strip().split()
                if not parts:
                    continue
                try:
                    values[key] = int(parts[0])
                except ValueError:
                    continue
        total = values.get("MemTotal", 0)
        if total <= 0:
            return empty
        if "MemAvailable" in values:
            available = values["MemAvailable"]
        else:
            available = (
                values.get("MemFree", 0)
                + values.get("Buffers", 0)
                + values.get("Cached", 0)
            )
        used_percent = max(0.0, min(100.0, (total - available) / total * 100.0))
        return {
            "total_kb": float(total),
            "available_kb": float(available),
            "used_percent": round(used_percent, 1),
        }
    except OSError:
        return empty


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
def status(request: Request) -> dict:
    settings = get_settings()
    db_ok = check_database()
    browser = _browser_status(settings)
    healthy = db_ok and browser["reachable"]
    # RAM пула браузеров (этап 4/9): gauge + алерт при превышении порога.
    # AlertService — из app.state (персистентный кулдаун между опросами);
    # если отсутствует (тесты) — только отчёт, без алерта.
    memory = read_memory_info()
    alerts: Any = getattr(request.app.state, "alerts", None)
    if alerts is not None:
        # Алерт не критичен для статуса: сбой подавляем.
        with contextlib.suppress(Exception):
            alerts.maybe_alert_ram(memory["used_percent"])
    return {
        "status": "ok" if healthy else "degraded",
        "database": db_ok,
        "browser": browser,
        "memory": memory,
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
