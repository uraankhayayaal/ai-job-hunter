"""LLM Gateway (BYO): per-user провайдер, Fernet-шифрование, лимиты, fallback.

У платформы нет ключей: без ключа пользователя цикл идёт в детерминированном
режиме (llm=None). Ключ шифруется Fernet и нигде не логируется.

Функции принимают SqlStorage (core) + Settings (конфиг бэкенда): доменные
данные — через core/storage, а шифрование/сборка клиента/лимиты — здесь.
"""
from __future__ import annotations

import logging
from datetime import date
from typing import Any

import httpx

from backend.app.config import Settings
from core.dates import today_str
from core.llm.client import LLMClient, LLMError
from core.llm.crypto import CryptoError, decrypt_key, encrypt_key
from core.storage.sql import SqlStorage

logger = logging.getLogger(__name__)

PROVIDERS: tuple[str, ...] = ("openai", "anthropic")


class LLMConfigError(Exception):
    """Некорректные настройки LLM (провайдер, отсутствие Fernet-ключа)."""


def _today() -> date:
    return date.fromisoformat(today_str())


# ------------------------------------------------------------- настройки
def save_settings(
    storage: SqlStorage,
    settings: Settings,
    *,
    provider: str,
    base_url: str | None = None,
    model: str | None = None,
    api_key: str | None = None,
) -> None:
    """Сохранить настройки: зашифровать ключ (если задан) и upsert.

    api_key=None — не менять существующий ключ; api_key="" — очистить ключ.
    """
    if provider not in PROVIDERS:
        raise LLMConfigError(f"неподдерживаемый провайдер: {provider!r}")
    row = storage.load_llm_settings()
    if api_key is None:
        encrypted = (row or {}).get("api_key_encrypted")
    elif not api_key.strip():
        encrypted = None
    else:
        if not settings.fernet_key:
            raise LLMConfigError(
                "FERNET_KEY не задан — нельзя зашифровать ключ LLM"
            )
        encrypted = encrypt_key(api_key, settings.fernet_key)
    storage.save_llm_settings(
        provider=provider,
        base_url=base_url,
        model=model,
        api_key_encrypted=encrypted,
    )


def clear_settings(storage: SqlStorage) -> None:
    storage.clear_llm_settings()


def public_view(storage: SqlStorage, settings: Settings) -> dict[str, Any]:
    """Настройки для API (без ключа) + индикатор детерминированного режима."""
    row = storage.load_llm_settings()
    has_key = bool(row and row["api_key_encrypted"])
    used = storage.load_llm_usage(_today())
    limit = settings.llm_daily_token_limit
    if not has_key:
        reason = "no_key"
    elif limit > 0 and used >= limit:
        reason = "token_limit"
    else:
        reason = None
    return {
        "provider": (row or {}).get("provider") or "openai",
        "base_url": (row or {}).get("base_url"),
        "model": (row or {}).get("model"),
        "has_key": has_key,
        "tokens_used_today": used,
        "daily_token_limit": limit,
        "deterministic": reason is not None,
        "deterministic_reason": reason,
    }


# ------------------------------------------------------------- клиент
def build_llm_client(
    storage: SqlStorage, settings: Settings
) -> tuple[LLMClient | None, str]:
    """Собрать LLM-клиент пользователя. Возвращает (client, reason).

    reason: "ok" | "no_key" | "token_limit".
    """
    row = storage.load_llm_settings()
    if row is None or not row["api_key_encrypted"]:
        return None, "no_key"
    limit = settings.llm_daily_token_limit
    if limit > 0 and storage.load_llm_usage(_today()) >= limit:
        return None, "token_limit"
    try:
        key = decrypt_key(row["api_key_encrypted"], settings.fernet_key)
    except CryptoError as e:
        logger.error(
            "не удалось расшифровать ключ LLM (user %s): %s", storage.user_id, e
        )
        return None, "no_key"
    return (
        LLMClient(
            provider=row["provider"],
            base_url=row["base_url"] or None,
            api_key=key,
            model=row["model"] or None,
        ),
        "ok",
    )


# ------------------------------------------------------------- учёт токенов
def record_cycle_usage(storage: SqlStorage, llm: object) -> int:
    """Записать токены цикла (llm.total_tokens); вернуть итог за день."""
    tokens = getattr(llm, "total_tokens", 0) or 0
    if not isinstance(tokens, int) or tokens <= 0:
        return 0
    return storage.add_llm_usage(_today(), tokens)


def usage_today(storage: SqlStorage) -> int:
    return storage.load_llm_usage(_today())


# ------------------------------------------------------------- тестовый вызов
def test_connection(
    *,
    provider: str,
    base_url: str | None = None,
    model: str | None = None,
    api_key: str | None = None,
    timeout: float = 15.0,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """Тестовый вызов (ping). Возвращает {ok, model, error}; ключ не логируется."""
    if provider not in PROVIDERS:
        return {
            "ok": False,
            "model": model or "",
            "error": f"неподдерживаемый провайдер: {provider!r}",
        }
    if not api_key:
        return {"ok": False, "model": model or "", "error": "не задан API-ключ"}
    client = LLMClient(
        provider=provider,
        base_url=base_url,
        api_key=api_key,
        model=model,
        timeout=timeout,
        transport=transport,
    )
    try:
        reply = client.chat([{"role": "user", "content": "ping"}], max_tokens=16)
    except LLMError as e:
        return {"ok": False, "model": model or "", "error": str(e)}
    return {"ok": True, "model": model or "", "reply": (reply or "")[:200]}
