"""REST API: подключение hh.ru.

POST /hh/connection — «подключить hh.ru»: сохранить hash резюме на слоты
(таблица `resumes`). GET /hh/connection — статус (слоты, режим, CDP).
POST /hh/connection/test — тест (CDP доступен + есть слоты с hash).

Sidecar noVNC (этап 4, pool-режим): GET/POST/DELETE /hh/sidecar — старт/стоп
per-user браузера (логин hh.ru / решение капчи через noVNC);
POST /hh/sidecar/sync — экспорт storage_state из sidecar в пул.

Тонкая настройка слота — PUT /resumes/{slot}.
"""
from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Request

import backend.app.sidecar_gateway as sidecar_gw
from backend.app.alerting import notify_relogin
from backend.app.config import Settings, get_settings
from backend.app.deps import get_current_user, get_user_storage
from backend.app.errors import ApiError
from backend.app.hh_gateway import (
    browser_mode,
    build_source,
    get_pool,
    load_process_config,
    public_view,
    test_connection,
)
from backend.app.models import User
from backend.app.schemas.data import HHConnectRequest
from core.models import DEFAULT_SOURCE
from core.sources.base import CaptchaError, SourceError, SourceNotSupported
from core.storage.sql import SqlStorage

router = APIRouter(prefix="/hh", tags=["hh"])


@router.post("/connection")
def connect_hh(
    body: HHConnectRequest,
    storage: SqlStorage = Depends(get_user_storage),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Подключить hh.ru: сохранить hash резюме на слоты."""
    for slot, ref in body.resumes.items():
        slot = slot.strip()
        if not slot:
            raise ApiError("validation", "пустой слот резюме", 422)
        storage.upsert_resume(
            slot,
            role=ref.role,
            resume_hash=ref.hash,
            title=ref.title,
        )
    return public_view(storage, settings)


@router.get("/connection")
def get_connection(
    storage: SqlStorage = Depends(get_user_storage),
    settings: Settings = Depends(get_settings),
) -> dict:
    return public_view(storage, settings)


@router.post("/connection/test")
def test_hh_connection(
    storage: SqlStorage = Depends(get_user_storage),
    settings: Settings = Depends(get_settings),
) -> dict:
    return test_connection(storage, settings)


@router.get("/session")
def get_hh_session(
    request: Request,
    user: User = Depends(get_current_user),
    storage: SqlStorage = Depends(get_user_storage),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Пробник сессии hh.ru (уведомление о повторном логине в ЛК, этап 4).

    Открывает auth-required страницу (лента переговоров) и детектит редирект
    на логин. Если сессия истекла — событие relogin_required + алерт.
    Возвращает {logged_in, url, captcha, mode, checked_at}; если проверка
    невозможна (нет браузера/CDP) — logged_in=None.
    """
    cfg = load_process_config()
    source = build_source(storage, settings, config=cfg, name=DEFAULT_SOURCE)
    mode = browser_mode(settings)
    checked_at = datetime.now(UTC).isoformat()
    try:
        result = source.check_session()
    except SourceNotSupported as exc:
        raise ApiError("source_unsupported", str(exc), 409) from exc
    except CaptchaError as exc:
        # Капча не блокирует пробник: сообщаем, сессия — по редиректу.
        return {
            "logged_in": False,
            "url": "",
            "captcha": True,
            "mode": mode,
            "error": str(exc),
            "checked_at": checked_at,
        }
    except SourceError as exc:
        # Браузер недоступен / CDP-ошибка — проверка невозможна.
        return {
            "logged_in": None,
            "url": "",
            "captcha": False,
            "mode": mode,
            "error": str(exc),
            "checked_at": checked_at,
        }

    logged_in = bool(result.get("logged_in"))
    if not logged_in:
        notify_relogin(request, DEFAULT_SOURCE)

    return {
        "logged_in": logged_in,
        "url": result.get("url", ""),
        "captcha": bool(result.get("captcha", False)),
        "mode": mode,
        "checked_at": checked_at,
    }


# ------------------------------------------------- noVNC sidecar (этап 4)
@router.get("/sidecar")
def sidecar_status_endpoint(
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Статус noVNC-sidecar юзера (без VNC-пароля)."""
    return sidecar_gw.sidecar_status(settings, user.id)


@router.post("/sidecar")
def sidecar_start_endpoint(
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Запустить noVNC-sidecar юзера (идемпотентно).

    Возвращает novnc_url + vnc_password (только владельцу). Если у юзера уже
    есть storage_state в пуле — вливается в sidecar (та же сессия).
    """
    return sidecar_gw.sidecar_start(settings, user.id, get_pool(settings))


@router.delete("/sidecar")
def sidecar_stop_endpoint(
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Остановить noVNC-sidecar юзера."""
    return sidecar_gw.sidecar_stop(settings, user.id)


@router.post("/sidecar/sync")
def sidecar_sync_endpoint(
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Экспорт storage_state из sidecar в пул (после логина через noVNC)."""
    return sidecar_gw.sidecar_sync(settings, user.id, get_pool(settings))
