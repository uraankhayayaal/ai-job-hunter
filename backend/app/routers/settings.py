"""REST API: настройки LLM (BYO): провайдер, base_url, модель, ключ (Fernet).

Ключ не возвращается API (только has_key). Тестовый вызов — POST /settings/llm/test.
Без ключа цикл идёт в детерминированном режиме (см. llm_gateway.public_view).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends

from backend.app.config import Settings, get_settings
from backend.app.deps import get_user_storage
from backend.app.errors import ApiError
from backend.app.llm_gateway import (
    LLMConfigError,
    clear_settings,
    public_view,
    save_settings,
    test_connection,
)
from backend.app.schemas.data import LLMSettingsUpdate, LLMTestRequest, SettingsUpdate
from core.llm.crypto import CryptoError, decrypt_key
from core.storage.sql import SqlStorage

router = APIRouter(prefix="/settings", tags=["settings"])


@router.get("/llm")
def get_llm(
    storage: SqlStorage = Depends(get_user_storage),
    settings: Settings = Depends(get_settings),
) -> dict:
    return public_view(storage, settings)


@router.put("/llm")
def update_llm(
    body: LLMSettingsUpdate,
    storage: SqlStorage = Depends(get_user_storage),
    settings: Settings = Depends(get_settings),
) -> dict:
    row = storage.load_llm_settings() or {}
    provider = body.provider or row.get("provider") or "openai"
    base_url = row.get("base_url") if body.base_url is None else body.base_url
    model = row.get("model") if body.model is None else body.model
    try:
        save_settings(
            storage,
            settings,
            provider=provider,
            base_url=base_url,
            model=model,
            api_key=body.api_key,
        )
    except LLMConfigError as e:
        raise ApiError("llm_config", str(e), 400) from e
    return public_view(storage, settings)


@router.delete("/llm")
def delete_llm(storage: SqlStorage = Depends(get_user_storage)) -> dict:
    clear_settings(storage)
    return {"ok": True}


@router.post("/llm/test")
def test_llm(
    body: LLMTestRequest | None = None,
    storage: SqlStorage = Depends(get_user_storage),
    settings: Settings = Depends(get_settings),
) -> dict:
    body = body or LLMTestRequest()
    row = storage.load_llm_settings() or {}
    provider = body.provider or row.get("provider") or "openai"
    base_url = row.get("base_url") if body.base_url is None else body.base_url
    model = row.get("model") if body.model is None else body.model
    api_key = body.api_key
    if api_key is None and row.get("api_key_encrypted"):
        try:
            api_key = decrypt_key(row["api_key_encrypted"], settings.fernet_key)
        except CryptoError:
            api_key = None
    return test_connection(
        provider=provider,
        base_url=base_url,
        model=model,
        api_key=api_key,
    )


# ------------------------------------------------------------- настройки процесса
@router.get("/preferences")
def get_preferences(storage: SqlStorage = Depends(get_user_storage)) -> dict:
    """Настройки процесса: вилка, ключевые слова триажа, источники."""
    return storage.load_user_settings()


@router.put("/preferences")
def update_preferences(
    body: SettingsUpdate,
    storage: SqlStorage = Depends(get_user_storage),
) -> dict:
    """Обновить настройки процесса (None-поля сохраняют текущие значения)."""
    current = storage.load_user_settings()
    salary_range = (
        current["salary_range"] if body.salary_range is None else body.salary_range
    )
    triage_keywords = (
        current["triage_keywords"]
        if body.triage_keywords is None
        else body.triage_keywords
    )
    sources = current["sources"] if body.sources is None else body.sources
    return storage.save_user_settings(salary_range, triage_keywords, sources)
