"""REST API: вакансии (пул, фильтры, топ-10, статусы).

Данные — через core SqlStorage (изоляция по user_id). Статусы — только вперёд
(advance_status из core.status).
"""
from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Query, Request

from backend.app.alerting import notify_relogin
from backend.app.apply_service import perform_apply
from backend.app.config import Settings, get_settings
from backend.app.deps import get_user_storage
from backend.app.errors import ApiError
from backend.app.hh_gateway import build_source, load_process_config
from backend.app.limits import enforce_can_apply
from backend.app.schemas.data import ApplyRequest, VacancyUpdate
from backend.app.serializers import application_to_api, paginate, vacancy_to_api
from core.models import DEFAULT_SOURCE
from core.status import (
    TERMINAL_VACANCY_STATUSES,
    VACANCY_STATUS_RANK,
    VACANCY_STATUSES,
    advance_status,
)
from core.storage.sql import SqlStorage

router = APIRouter(prefix="/vacancies", tags=["vacancies"])


@router.get("")
def list_vacancies(
    storage: SqlStorage = Depends(get_user_storage),
    resume: str | None = Query(None, description="Слот резюме (R1/R2)"),
    status: str | None = Query(None, description="Статус"),
    top10: str | None = Query(None, description="да/нет"),
    relevance: str | None = Query(None, description="высокая/средняя/низкая"),
    source: str | None = Query(None, description="Источник (hh/habr/getmatch)"),
    q: str | None = Query(None, description="Поиск по компании/названию"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> dict:
    rows = storage.load_vacancies(resume)
    items: list[dict] = []
    for r in rows:
        if status and (r.get("статус") or "").strip() != status:
            continue
        if top10 and (r.get("топ10") or "").strip() != top10:
            continue
        if relevance and (r.get("релевантность") or "").strip() != relevance:
            continue
        if source and (r.get("source") or DEFAULT_SOURCE) != source:
            continue
        if q:
            qq = q.lower()
            hay = ((r.get("компания") or "") + " " + (r.get("вакансия") or "")).lower()
            if qq not in hay:
                continue
        items.append(vacancy_to_api(r))
    # свежие и с высоким fit_score сверху
    items.sort(key=lambda x: (x.get("fit_score") or 0, x.get("found_at") or ""), reverse=True)
    return paginate(items, limit, offset)


@router.get("/{vacancy_id}")
def get_vacancy(
    vacancy_id: str,
    storage: SqlStorage = Depends(get_user_storage),
    resume: str = Query(..., description="Слот резюме (R1/R2)"),
    source: str = Query(DEFAULT_SOURCE),
) -> dict:
    row = storage.find_vacancy(vacancy_id, resume, source)
    if row is None:
        raise ApiError("not_found", f"вакансия {vacancy_id} не найдена", 404)
    return vacancy_to_api(row)


@router.patch("/{vacancy_id}")
def update_vacancy(
    vacancy_id: str,
    body: VacancyUpdate,
    storage: SqlStorage = Depends(get_user_storage),
    resume: str = Query(..., description="Слот резюме (R1/R2)"),
    source: str = Query(DEFAULT_SOURCE),
) -> dict:
    current = storage.find_vacancy(vacancy_id, resume, source)
    if current is None:
        raise ApiError("not_found", f"вакансия {vacancy_id} не найдена", 404)
    if body.status is not None and body.status not in VACANCY_STATUSES:
        raise ApiError("validation", f"недопустимый статус: {body.status}", 422)
    update_row: dict = {
        "source": current.get("source") or DEFAULT_SOURCE,
        "id": vacancy_id,
        "резюме": resume,
    }
    if body.status is not None:
        new_st = advance_status(
            current.get("статус"), body.status,
            VACANCY_STATUS_RANK, TERMINAL_VACANCY_STATUSES,
        )
        if new_st is not None:
            update_row["статус"] = new_st
    if body.notes is not None:
        update_row["примечания"] = body.notes
    if body.relevance is not None:
        update_row["релевантность"] = body.relevance
    if body.fit_score is not None:
        update_row["fit_score"] = body.fit_score
    if body.top10 is not None:
        update_row["топ10"] = body.top10
    if body.important is not None:
        update_row["важное"] = body.important
    storage.upsert_vacancy(update_row)
    updated = storage.find_vacancy(vacancy_id, resume, source)
    return vacancy_to_api(updated) if updated else {}


@router.post("/{vacancy_id}/apply")
def apply_to_vacancy(
    vacancy_id: str,
    body: ApplyRequest,
    request: Request,
    storage: SqlStorage = Depends(get_user_storage),
    settings: Settings = Depends(get_settings),
    source: str = Query(DEFAULT_SOURCE, description="Источник вакансии (hh/habr/getmatch)"),
) -> dict:
    """Явный отклик (guard_check до отклика). CDP — через общий браузер.

    `manual=true` — ручной режим (отклик сделан на сайте, например habr/getmatch):
    source.apply не вызывается, только guard + фиксация в БД.
    """
    # Биллинг (этап 9): отклик — только при активной подписке
    # (self-host — безлимит).
    ok, reason = enforce_can_apply(storage, datetime.now(UTC))
    if not ok:
        raise ApiError("billing_required", reason, 402)
    cfg = load_process_config()
    src = build_source(storage, settings, config=cfg, name=source)
    result = perform_apply(
        storage,
        src,
        cfg,
        vacancy_id,
        body.resume,
        letter=body.letter,
        hypothesis=body.hypothesis,
        customization=body.customization,
        source_name=source,
        manual=body.manual,
    )
    st = result["status"]
    if st == "not_found":
        raise ApiError("not_found", result.get("error", "вакансия не найдена"), 404)
    if st == "blocked":
        guard = result.get("guard") or {}
        blocked_by = guard.get("summary", {}).get("blocked_by", [])
        msg = (
            f"отклик заблокирован: {', '.join(blocked_by)}"
            if blocked_by
            else "отклик заблокирован гвардом"
        )
        raise ApiError("guard_blocked", msg, 409, details=guard)
    if st == "needs_captcha":
        raise ApiError("needs_captcha", "капча на hh.ru — решите через VNC и повторите", 424)
    if st == "needs_relogin":
        notify_relogin(request, source)
        raise ApiError(
            "needs_relogin",
            "сессия hh.ru истекла — войдите заново (ЛК → hh.ru) и повторите",
            424,
        )
    if st == "unsupported":
        raise ApiError("source_unsupported", result.get("error", "отклик не поддерживается"), 409)
    if st == "error":
        raise ApiError("apply_failed", result.get("error", "отклик не выполнен"), 502)
    return {
        "status": "applied",
        "application": application_to_api(result["application"]) if result.get("application") else None,
        "vacancy": vacancy_to_api(result["vacancy"]) if result.get("vacancy") else None,
    }
