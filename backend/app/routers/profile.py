"""REST API: профиль (исключённые компании, хэши резюме).

raw_markdown не управляется API — при PUT сохраняется без изменений.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select

from backend.app.deps import get_user_storage
from backend.app.schemas.data import ProfileUpdate
from core.sql_schema import profile
from core.storage.sql import SqlStorage

router = APIRouter(prefix="/profile", tags=["profile"])


def _current_raw(storage: SqlStorage) -> str:
    with storage.engine.connect() as conn:
        row = conn.execute(
            select(profile.c.raw_markdown).where(profile.c.user_id == storage.user_id)
        ).scalar_one_or_none()
    return row or ""


@router.get("")
def get_profile(storage: SqlStorage = Depends(get_user_storage)) -> dict:
    return {
        "excluded_companies": storage.load_excluded_companies(),
        "resume_hashes": storage.load_resume_hashes(),
    }


@router.put("")
def update_profile(
    body: ProfileUpdate, storage: SqlStorage = Depends(get_user_storage)
) -> dict:
    excluded = (
        body.excluded_companies
        if body.excluded_companies is not None
        else storage.load_excluded_companies()
    )
    hashes = (
        body.resume_hashes
        if body.resume_hashes is not None
        else storage.load_resume_hashes()
    )
    storage.save_profile(excluded, hashes, raw=_current_raw(storage))
    return {
        "excluded_companies": storage.load_excluded_companies(),
        "resume_hashes": storage.load_resume_hashes(),
    }
