"""REST API: слоты резюме (R1/R2): список и обновление."""
from __future__ import annotations

from fastapi import APIRouter, Depends

from backend.app.deps import get_user_storage
from backend.app.errors import ApiError
from backend.app.schemas.data import ResumeUpdate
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
    rec = storage.upsert_resume(
        slot,
        role=body.role,
        resume_hash=body.resume_hash,
        keywords=body.keywords,
        title=body.title,
    )
    return {"slot": slot, **rec}
