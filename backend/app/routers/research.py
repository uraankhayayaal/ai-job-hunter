"""REST API: лог исследований вакансий (append-only история, чтение)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from backend.app.deps import get_user_storage
from backend.app.serializers import paginate, research_to_api
from core.storage.sql import SqlStorage

router = APIRouter(prefix="/research", tags=["research"])


@router.get("")
def list_research(
    storage: SqlStorage = Depends(get_user_storage),
    resume: str | None = Query(None, description="Слот резюме (R1/R2)"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> dict:
    rows = storage.load_research()
    items: list[dict] = []
    for r in rows:
        if resume and (r.get("резюме") or "").strip() != resume:
            continue
        items.append(research_to_api(r))
    # новые сверху
    items.sort(key=lambda x: (x.get("date") or "", x.get("vacancy_id") or ""), reverse=True)
    return paginate(items, limit, offset)
