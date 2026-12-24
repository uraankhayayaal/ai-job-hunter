"""REST API: отклики (список, фильтры, статусы).

Данные — через core SqlStorage (изоляция по user_id). Статусы — только вперёд.
PATCH обновляет последний отклик на вакансию в слоте (по дате).
"""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, Query

from backend.app.deps import get_user_storage
from backend.app.errors import ApiError
from backend.app.schemas.data import ApplicationUpdate
from backend.app.serializers import application_to_api, paginate
from core.dates import parse_date
from core.models import DEFAULT_SOURCE
from core.status import (
    APPLICATION_STATUS_RANK,
    APPLICATION_STATUSES,
    TERMINAL_APPLICATION_STATUSES,
    advance_status,
)
from core.storage.sql import SqlStorage

router = APIRouter(prefix="/applications", tags=["applications"])


def _latest_for_slot(apps: list[dict], vacancy_id: str) -> dict | None:
    """Последний отклик на вакансию в слоте (по дате)."""
    vid = vacancy_id.strip()
    cands = [a for a in apps if (a.get("вакансия_id") or "").strip() == vid]
    if not cands:
        return None

    def _key(a: dict) -> date:
        return parse_date(a.get("дата")) or date.min

    return max(cands, key=_key)


@router.get("")
def list_applications(
    storage: SqlStorage = Depends(get_user_storage),
    resume: str | None = Query(None, description="Слот резюме (R1/R2)"),
    status: str | None = Query(None, description="Статус"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> dict:
    rows = storage.load_applications(resume)
    items: list[dict] = []
    for r in rows:
        if status and (r.get("статус") or "").strip() != status:
            continue
        items.append(application_to_api(r))
    items.sort(key=lambda x: x.get("applied_at") or "", reverse=True)
    return paginate(items, limit, offset)


@router.patch("/{vacancy_id}")
def update_application(
    vacancy_id: str,
    body: ApplicationUpdate,
    storage: SqlStorage = Depends(get_user_storage),
    resume: str = Query(..., description="Слот резюме (R1/R2)"),
    source: str = Query(DEFAULT_SOURCE),
) -> dict:
    latest = _latest_for_slot(storage.load_applications(resume), vacancy_id)
    if latest is None:
        raise ApiError("not_found", f"отклик на {vacancy_id} не найден", 404)
    if body.status is not None and body.status not in APPLICATION_STATUSES:
        raise ApiError("validation", f"недопустимый статус: {body.status}", 422)
    update_row: dict = {
        "source": latest.get("source") or DEFAULT_SOURCE,
        "вакансия_id": vacancy_id,
        "резюме": resume,
        "дата": latest.get("дата"),
    }
    if body.status is not None:
        new_st = advance_status(
            latest.get("статус"), body.status,
            APPLICATION_STATUS_RANK, TERMINAL_APPLICATION_STATUSES,
        )
        if new_st is not None:
            update_row["статус"] = new_st
    if body.notes is not None:
        update_row["примечания"] = body.notes
    storage.upsert_application(update_row)
    updated = _latest_for_slot(storage.load_applications(resume), vacancy_id)
    return application_to_api(updated) if updated else {}
