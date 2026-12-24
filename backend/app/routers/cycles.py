"""REST API: циклы (журнал). Чтение — прямой запрос к таблице cycles.

Storage ABC не имеет метода для циклов (пишет их job runner), поэтому здесь
читаем таблицу напрямую через engine storage (изоляция по user_id).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select

from backend.app.deps import get_user_storage
from backend.app.errors import ApiError
from core.sql_schema import cycles
from core.storage.sql import SqlStorage

router = APIRouter(prefix="/cycles", tags=["cycles"])


def _cycle_to_api(r) -> dict:
    return {
        "id": r["id"],
        "started_at": r["started_at"].isoformat() if r["started_at"] else None,
        "ended_at": r["ended_at"].isoformat() if r["ended_at"] else None,
        "summary": r["summary"],
        "metrics": r["metrics"],
        "created_at": r["created_at"].isoformat() if r["created_at"] else None,
    }


@router.get("")
def list_cycles(storage: SqlStorage = Depends(get_user_storage)) -> dict:
    with storage.engine.connect() as conn:
        rows = conn.execute(
            select(cycles)
            .where(cycles.c.user_id == storage.user_id)
            .order_by(cycles.c.id.desc())
        ).mappings().all()
    return {"items": [_cycle_to_api(r) for r in rows]}


@router.get("/current")
def current_cycle(storage: SqlStorage = Depends(get_user_storage)) -> dict:
    with storage.engine.connect() as conn:
        row = conn.execute(
            select(cycles)
            .where(cycles.c.user_id == storage.user_id)
            .order_by(cycles.c.id.desc())
            .limit(1)
        ).mappings().first()
    if row is None:
        raise ApiError("not_found", "циклов нет", 404)
    return _cycle_to_api(row)
