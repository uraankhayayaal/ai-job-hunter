"""REST API: подключение hh.ru (промежуточный вариант — общий браузер).

POST /hh/connection — «подключить hh.ru»: сохранить hash резюме на слоты
(таблица `resumes`). GET /hh/connection — статус (слоты, режим, CDP).
POST /hh/connection/test — тест (CDP доступен + есть слоты с hash).

Сессия — в общем CDP-браузере (единый контекст); per-user контекст — этап 4
(контракт не меняется, см. hh_gateway). Тонкая настройка слота — PUT /resumes/{slot}.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends

from backend.app.config import Settings, get_settings
from backend.app.deps import get_user_storage
from backend.app.errors import ApiError
from backend.app.hh_gateway import public_view, test_connection
from backend.app.schemas.data import HHConnectRequest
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
