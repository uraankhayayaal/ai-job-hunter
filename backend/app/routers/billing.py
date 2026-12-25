"""REST API: биллинг — подписка (trial/pro), метринг, оплата (ЮKassa), топ-апы.

SaaS-надстройка (open-core): не требуется для self-host — отключается
флагом BILLING_ENABLED=false (синтетическая pro-подписка, 503 на платежи).

GET  /billing/subscription — текущая подписка (+ бэкфилл trial, лимиты, баланс).
GET  /billing/usage        — метринг использования (циклы, токены, отклики).
GET  /billing/packages     — каталог пакетов токенов (топ-апы).
POST /billing/subscribe    — создать платёж за Pro (redirect в ЮKassa).
POST /billing/topup        — создать платёж за пакет токенов (redirect в ЮKassa).
POST /billing/webhook      — публичный webhook ЮKassa (проверка X-Signature;
                             идемпотентно по payment_id).
"""
from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy import select

from backend.app.billing_service import (
    ensure_trial_subscription,
    handle_payment_succeeded,
    subscribe_pro,
    subscribe_tokens,
)
from backend.app.config import Settings, get_settings
from backend.app.db import get_engine
from backend.app.deps import get_user_storage
from backend.app.errors import ApiError
from backend.app.models import User
from backend.app.yookassa import YooKassaClient, YooKassaError
from core.billing import get_tier, subscription_active
from core.storage.sql import SqlStorage
from core.workspace import Workspace

router = APIRouter(prefix="/billing", tags=["billing"])


def get_yookassa(settings: Settings = Depends(get_settings)) -> Iterator[YooKassaClient]:
    """Клиент ЮKassa на запрос (закрывается после). В тестах — override с mock."""
    yk = YooKassaClient(
        settings.yookassa_shop_id,
        settings.yookassa_secret_key,
        settings.yookassa_base_url,
    )
    try:
        yield yk
    finally:
        yk.close()


class TopupRequest(BaseModel):
    """Запрос топ-апа: id пакета токенов (см. GET /billing/packages)."""

    package_id: str


def _require_configured(yk: YooKassaClient) -> None:
    if not yk.configured:
        raise ApiError(
            "billing_not_configured",
            "платёжный шлюз не настроен (YOOKASSA_SHOP_ID / YOOKASSA_SECRET_KEY)",
            503,
        )


def _require_billing_enabled(settings: Settings) -> None:
    """Self-host (billing выключен): платежи недоступны."""
    if not settings.billing_enabled:
        raise ApiError("billing_disabled", "биллинг отключён (self-host)", 503)


def _subscription_view(storage: SqlStorage, now: datetime, settings: Settings) -> dict:
    if not settings.billing_enabled:
        # Self-host (open-core): владелец системы безлимитен, тарифов нет.
        # max_resumes=None — безлимит (фронтенд показывает «безлимит»).
        return {
            "tier": "pro",
            "trial_started_at": None,
            "trial_ends_at": None,
            "pro_started_at": None,
            "pro_renews_at": None,
            "status": "active",
            "active": True,
            "billing_enabled": False,
            "max_resumes": None,
            "resume_count": storage.count_resumes(),
            "token_balance": storage.load_token_balance(),
            "pro_price_rub": 0,
        }
    sub = ensure_trial_subscription(storage, now)
    limits = get_tier(sub.get("tier"))
    return {
        **sub,
        "active": subscription_active(sub, now),
        "billing_enabled": True,
        "max_resumes": limits.max_resumes,
        "resume_count": storage.count_resumes(),
        "token_balance": storage.load_token_balance(),
        "pro_price_rub": settings.pro_price_rub,
    }


@router.get("/subscription")
def get_subscription(
    storage: SqlStorage = Depends(get_user_storage),
    settings: Settings = Depends(get_settings),
) -> dict:
    now = datetime.now(UTC)
    return _subscription_view(storage, now, settings)


@router.get("/usage")
def get_usage(
    storage: SqlStorage = Depends(get_user_storage),
    settings: Settings = Depends(get_settings),
) -> dict:
    now = datetime.now(UTC)
    summary = storage.usage_summary()
    if not settings.billing_enabled:
        # Self-host: безлимит, метринг остаётся для информирования.
        summary["max_resumes"] = None
        summary["active"] = True
        summary["billing_enabled"] = False
        return summary
    sub = ensure_trial_subscription(storage, now)
    limits = get_tier(sub.get("tier"))
    summary["max_resumes"] = limits.max_resumes
    summary["active"] = subscription_active(sub, now)
    summary["billing_enabled"] = True
    return summary


@router.get("/packages")
def list_packages(settings: Settings = Depends(get_settings)) -> dict:
    """Каталог пакетов токенов (топ-апы): id, объём, цена.

    Self-host — пустой каталог (платёжный шлюз не используется).
    """
    if not settings.billing_enabled:
        return {"packages": []}
    return {"packages": [pkg.model_dump() for pkg in settings.token_packages]}


@router.post("/subscribe")
def subscribe(
    storage: SqlStorage = Depends(get_user_storage),
    yk: YooKassaClient = Depends(get_yookassa),
    settings: Settings = Depends(get_settings),
) -> dict:
    _require_billing_enabled(settings)
    _require_configured(yk)
    try:
        return subscribe_pro(storage, yk, settings)
    except YooKassaError as e:
        raise ApiError("billing_error", str(e), 502) from e


@router.post("/topup")
def topup(
    body: TopupRequest,
    storage: SqlStorage = Depends(get_user_storage),
    yk: YooKassaClient = Depends(get_yookassa),
    settings: Settings = Depends(get_settings),
) -> dict:
    _require_billing_enabled(settings)
    _require_configured(yk)
    try:
        return subscribe_tokens(storage, yk, settings, body.package_id)
    except ValueError as e:
        raise ApiError("unknown_package", str(e), 400) from e
    except YooKassaError as e:
        raise ApiError("billing_error", str(e), 502) from e


def _get_user_email(user_id: int) -> str | None:
    """Email пользователя (для чека 54-ФЗ); None, если пользователь не найден."""
    with get_engine().connect() as conn:
        return conn.execute(select(User.email).where(User.id == user_id)).scalar_one_or_none()


@router.post("/webhook")
async def webhook(
    request: Request,
    yk: YooKassaClient = Depends(get_yookassa),
    settings: Settings = Depends(get_settings),
) -> dict:
    _require_billing_enabled(settings)
    raw = await request.body()
    signature = request.headers.get("X-Signature", "")
    if not yk.verify_webhook(raw, signature):
        raise ApiError("invalid_signature", "подпись webhook не совпадает", 400)
    event = json.loads(raw.decode("utf-8"))
    obj = event.get("object") or {}
    if event.get("event") == "payment.succeeded" and obj.get("status") == "succeeded":
        metadata = obj.get("metadata") or {}
        user_id = metadata.get("user_id")
        if user_id is not None:
            storage = SqlStorage(
                Workspace(user_id=int(user_id), db_url=settings.database_url),
                engine=get_engine(),
            )
            handle_payment_succeeded(
                storage,
                obj.get("id"),
                metadata,
                yk=yk,
                customer_email=_get_user_email(int(user_id)),
            )
    return {"ok": True}
