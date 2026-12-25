"""REST API: слоты резюме (R1/R2): список, обновление, история, поднятие."""
from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Request

from backend.app.alerting import notify_relogin
from backend.app.boost_service import perform_boost
from backend.app.config import Settings, get_settings
from backend.app.deps import get_user_storage
from backend.app.errors import ApiError
from backend.app.hh_gateway import build_source, load_process_config
from backend.app.limits import enforce_can_create_resume
from backend.app.schemas.data import ResumeHistoryEntry, ResumeUpdate
from core.models import DEFAULT_SOURCE
from core.storage.sql import SqlStorage

router = APIRouter(prefix="/resumes", tags=["resumes"])


@router.get("")
def list_resumes(storage: SqlStorage = Depends(get_user_storage)) -> dict:
    resumes = storage.load_resumes()
    items = [{"slot": slot, **rec} for slot, rec in sorted(resumes.items())]
    return {"items": items}


@router.put("/{slot}")
def upsert_resume(
    slot: str,
    body: ResumeUpdate,
    storage: SqlStorage = Depends(get_user_storage),
) -> dict:
    slot = slot.strip()
    if not slot:
        raise ApiError("validation", "пустой слот резюме", 422)
    # Биллинг (этап 9): новый слот резюме — только в пределах лимита тарифа
    # (self-host — безлимит).
    existing = storage.load_resumes()
    if slot not in existing:
        ok, reason = enforce_can_create_resume(storage, len(existing), datetime.now(UTC))
        if not ok:
            raise ApiError("billing_required", reason, 402)
    rec = storage.upsert_resume(
        slot,
        role=body.role,
        resume_hash=body.resume_hash,
        keywords=body.keywords,
        title=body.title,
        visibility=body.visibility,
    )
    return {"slot": slot, **rec}


@router.get("/{slot}/history")
def resume_history(
    slot: str,
    storage: SqlStorage = Depends(get_user_storage),
) -> dict:
    """История правок резюме по слоту (новые сверху)."""
    slot = slot.strip()
    if not slot:
        raise ApiError("validation", "пустой слот резюме", 422)
    items = storage.load_resume_history(slot)
    return {"slot": slot, "items": items}


@router.post("/{slot}/history")
def append_resume_history(
    slot: str,
    body: ResumeHistoryEntry,
    storage: SqlStorage = Depends(get_user_storage),
) -> dict:
    """Добавить запись в историю правок резюме (что/зачем/влияние)."""
    slot = slot.strip()
    if not slot:
        raise ApiError("validation", "пустой слот резюме", 422)
    rec = storage.append_resume_history(
        slot,
        cycle=body.cycle,
        changed=body.changed,
        hypothesis=body.hypothesis,
        impact=body.impact,
    )
    return {"slot": slot, **rec}


@router.post("/{slot}/boost")
def boost_resume(
    slot: str,
    request: Request,
    storage: SqlStorage = Depends(get_user_storage),
    settings: Settings = Depends(get_settings),
) -> dict:
    """Явное поднятие резюме (кулдаун ручных поднятий). CDP — через общий браузер."""
    slot = slot.strip().upper()
    cfg = load_process_config()
    source = build_source(storage, settings, config=cfg)
    result = perform_boost(storage, source, cfg, slot)
    st = result["status"]
    if st == "not_found":
        raise ApiError("not_found", result.get("error", "слот резюме не найден"), 404)
    if st == "cooldown":
        raise ApiError(
            "cooldown",
            result.get("error", "кулдаун ручных поднятий"),
            409,
            details={
                "last_boosted_at": result.get("last_boosted_at"),
                "retry_after": result.get("retry_after"),
            },
        )
    if st == "needs_captcha":
        raise ApiError("needs_captcha", "капча на hh.ru — решите через VNC и повторите", 424)
    if st == "needs_relogin":
        notify_relogin(request, DEFAULT_SOURCE)
        raise ApiError(
            "needs_relogin",
            "сессия hh.ru истекла — войдите заново (ЛК → hh.ru) и повторите",
            424,
        )
    if st == "unsupported":
        raise ApiError(
            "source_unsupported",
            result.get("error", "поднятие не поддерживается"),
            409,
        )
    if st == "error":
        raise ApiError("boost_failed", result.get("error", "поднятие не выполнено"), 502)
    return {
        "status": "boosted",
        "slot": slot,
        "boosted_at": result.get("boosted_at"),
        "evidence": result.get("evidence"),
    }
