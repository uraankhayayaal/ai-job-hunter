"""Sidecar-гейтвей (этап 4): per-user noVNC-браузер для логина hh.ru и капчи.

Прокси к control service в browser-контейнере (host-сеть,
``BROWSER_SIDECAR_CONTROL_URL``, по умолчанию ``127.0.0.1:9230``). Флоу:

- «подключить hh.ru»: старт sidecar → юзер логинится через noVNC → sync
  (экспорт storage_state из sidecar → ``BrowserPool.store_state``).
- Капча: job ``needs_captcha`` → старт sidecar (текущий state пула вливается
  в sidecar — та же сессия) → юзер решает капчу через noVNC → sync → retry.

Sidecar доступен только в pool-режиме (``BROWSER_POOL_ENABLED``): в shared-
режиме сессия живёт в профиле общего браузера.
"""
from __future__ import annotations

import logging

import httpx

from backend.app.config import Settings
from backend.app.errors import ApiError
from core.browser import BrowserPool

logger = logging.getLogger(__name__)

_TIMEOUT = 45.0  # старт sidecar: Xvfb + x11vnc + Chromium (ready_timeout 30s)

_HH_DOMAINS = ("hh.ru",)


def _request(
    settings: Settings,
    method: str,
    path: str,
    *,
    json_body: dict | None = None,
    transport: httpx.BaseTransport | None = None,
) -> tuple[int, dict]:
    """Запрос к control service. Возвращает (status, payload)."""
    url = f"{settings.browser_sidecar_control_url.rstrip('/')}{path}"
    headers = {}
    if settings.browser_sidecar_control_token:
        headers["X-Control-Token"] = settings.browser_sidecar_control_token
    try:
        with httpx.Client(timeout=_TIMEOUT, headers=headers, transport=transport) as client:
            r = client.request(method, url, json=json_body)
    except httpx.HTTPError as exc:
        raise ApiError(
            "browser_unavailable",
            f"sidecar control service недоступен: {exc}",
            503,
        ) from exc
    try:
        payload = r.json()
    except ValueError:
        payload = {"error": r.text[:200]}
    if not isinstance(payload, dict):
        payload = {"error": str(payload)}
    return r.status_code, payload


def _raise_upstream(status: int, payload: dict) -> None:
    """Ошибки control service → ApiError."""
    msg = str(payload.get("error") or payload)
    if status == 404:
        raise ApiError("not_found", msg, 404)
    if status == 503:
        raise ApiError("limit", msg, 503)
    if status == 401:
        raise ApiError("misconfigured", f"control service: ошибка авторизации: {msg}", 500)
    raise ApiError("upstream_error", f"control service: {msg}", 502)


def _require_pool_mode(settings: Settings) -> None:
    if not settings.browser_pool_enabled:
        raise ApiError(
            "conflict",
            "sidecar доступен только в pool-режиме (BROWSER_POOL_ENABLED=true)",
            409,
        )


def _hh_session(state: dict) -> bool:
    """Эвристика: в storage_state есть cookies домена hh.ru."""
    cookies = state.get("cookies") if isinstance(state, dict) else None
    if not isinstance(cookies, list):
        return False
    for c in cookies:
        if not isinstance(c, dict):
            continue
        domain = str(c.get("domain") or "")
        if any(domain == d or domain.endswith("." + d) for d in _HH_DOMAINS):
            return True
    return False


def sidecar_status(
    settings: Settings,
    user_id: int,
    *,
    transport: httpx.BaseTransport | None = None,
) -> dict:
    """Статус sidecar юзера (без VNC-пароля)."""
    _require_pool_mode(settings)
    status, payload = _request(settings, "GET", "/sidecars", transport=transport)
    if status != 200:
        _raise_upstream(status, payload)
    for info in payload.get("sidecars", []):
        if isinstance(info, dict) and int(info.get("user_id", -1)) == int(user_id):
            return {"running": True, **info}
    return {"running": False}


def sidecar_start(
    settings: Settings,
    user_id: int,
    pool: BrowserPool,
    *,
    transport: httpx.BaseTransport | None = None,
) -> dict:
    """Запустить sidecar юзера (идемпотентно).

    Если у юзера уже есть storage_state в пуле — вливается в sidecar:
    юзер попадает в ту же сессию (логин или решение капчи).
    """
    _require_pool_mode(settings)
    status, payload = _request(
        settings, "POST", f"/sidecars/{int(user_id)}", transport=transport
    )
    if status not in (200, 201):
        _raise_upstream(status, payload)
    state = pool.load_state(int(user_id))
    if state:
        st, pl = _request(
            settings,
            "POST",
            f"/sidecars/{int(user_id)}/state",
            json_body=state,
            transport=transport,
        )
        if st != 200:
            _raise_upstream(st, pl)
        payload["state_injected"] = True
    return payload


def sidecar_stop(
    settings: Settings,
    user_id: int,
    *,
    transport: httpx.BaseTransport | None = None,
) -> dict:
    """Остановить sidecar юзера."""
    _require_pool_mode(settings)
    status, payload = _request(
        settings, "DELETE", f"/sidecars/{int(user_id)}", transport=transport
    )
    if status == 404:
        return {"stopped": False}
    if status != 200:
        _raise_upstream(status, payload)
    return {"stopped": bool(payload.get("stopped", False))}


def sidecar_sync(
    settings: Settings,
    user_id: int,
    pool: BrowserPool,
    *,
    transport: httpx.BaseTransport | None = None,
) -> dict:
    """Экспортировать storage_state из sidecar и сохранить в пул.

    Вызывается после логина юзера в hh.ru через noVNC (или решения капчи):
    cookies sidecar становятся сессией юзера для пула.
    """
    _require_pool_mode(settings)
    status, payload = _request(
        settings, "GET", f"/sidecars/{int(user_id)}/state", transport=transport
    )
    if status == 404:
        raise ApiError("conflict", "sidecar не запущен (POST /hh/sidecar)", 409)
    if status != 200:
        _raise_upstream(status, payload)
    state = payload if isinstance(payload, dict) else {}
    pool.store_state(int(user_id), state)
    return {"saved": True, "hh_session": _hh_session(state)}
