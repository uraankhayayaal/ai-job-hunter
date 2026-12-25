"""LLM Gateway: BYO (per-user провайдер) + дефолтная модель платформы, лимиты, баланс.

Приоритет: BYO-ключ пользователя (user_llm, Fernet) > дефолтная модель
платформы (ключ из env, токены списываются с token_balance). Без доступной
модели цикл идёт в детерминированном режиме (llm=None). Ключи не логируются.

Функции принимают SqlStorage (core) + Settings (конфиг бэкенда): доменные
данные — через core/storage, а шифрование/сборка клиента/лимиты/баланс — здесь.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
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


@dataclass(frozen=True)
class LLMSelection:
    """Результат выбора LLM: клиент + причина + источник.

    reason: "ok" | "no_key" | "token_limit" | "no_tokens".
    source: "byo" | "platform" | None (None, если клиента нет).
    """

    client: LLMClient | None
    reason: str
    source: str | None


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
    """Настройки для API (без ключа) + источник LLM (BYO/платформа/детерминированный)."""
    row = storage.load_llm_settings()
    has_key = bool(row and row["api_key_encrypted"])
    used = storage.load_llm_usage(_today())
    limit = settings.llm_daily_token_limit
    sel = build_llm_client(storage, settings)
    return {
        "provider": (row or {}).get("provider") or "openai",
        "base_url": (row or {}).get("base_url"),
        "model": (row or {}).get("model"),
        "has_key": has_key,
        "tokens_used_today": used,
        "daily_token_limit": limit,
        "platform_available": bool(settings.platform_llm_api_key),
        "token_balance": storage.load_token_balance(),
        "source": sel.source,
        "deterministic": sel.client is None,
        "deterministic_reason": sel.reason if sel.client is None else None,
    }


# ------------------------------------------------------------- клиент
def build_llm_client(storage: SqlStorage, settings: Settings) -> LLMSelection:
    """Собрать LLM-клиент. Приоритет: BYO-ключ > дефолтная модель платформы.

    Дневной лимит токенов действует для обоих источников. Дефолтная модель
    платформы требует ненулевой баланс токенов.
    """
    limit = settings.llm_daily_token_limit
    if limit > 0 and storage.load_llm_usage(_today()) >= limit:
        return LLMSelection(client=None, reason="token_limit", source=None)

    # BYO (ключ пользователя) — приоритет
    row = storage.load_llm_settings()
    if row is not None and row["api_key_encrypted"]:
        try:
            key = decrypt_key(row["api_key_encrypted"], settings.fernet_key)
        except CryptoError as e:
            logger.error(
                "не удалось расшифровать ключ LLM (user %s): %s",
                storage.user_id,
                e,
            )
        else:
            return LLMSelection(
                client=LLMClient(
                    provider=row["provider"],
                    base_url=row["base_url"] or None,
                    api_key=key,
                    model=row["model"] or None,
                ),
                reason="ok",
                source="byo",
            )

    # Дефолтная модель платформы (ключ из env, токены с баланса)
    if settings.platform_llm_api_key:
        if storage.load_token_balance() > 0:
            return LLMSelection(
                client=LLMClient(
                    provider=settings.platform_llm_provider,
                    base_url=settings.platform_llm_base_url or None,
                    api_key=settings.platform_llm_api_key,
                    model=settings.platform_llm_model or None,
                ),
                reason="ok",
                source="platform",
            )
        return LLMSelection(client=None, reason="no_tokens", source=None)

    return LLMSelection(client=None, reason="no_key", source=None)


# ------------------------------------------------------------- учёт токенов
def record_cycle_usage(storage: SqlStorage, llm: object) -> int:
    """Записать токены цикла (llm.total_tokens); вернуть итог за день."""
    tokens = getattr(llm, "total_tokens", 0) or 0
    if not isinstance(tokens, int) or tokens <= 0:
        return 0
    return storage.add_llm_usage(_today(), tokens)


def deduct_balance(storage: SqlStorage, llm: object) -> int:
    """Списать токены цикла (llm.total_tokens) с баланса; вернуть остаток."""
    tokens = getattr(llm, "total_tokens", 0) or 0
    if not isinstance(tokens, int) or tokens <= 0:
        return storage.load_token_balance()
    return storage.deduct_tokens(tokens)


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
