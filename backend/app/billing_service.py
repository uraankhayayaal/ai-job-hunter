"""Сервис биллинга: trial при регистрации, оплата Pro (ЮKassa), webhook.

Ядро лимитов — core/billing.py; здесь только оркестрация: чтение/запись
подписки (SqlStorage), создание платежа (YooKassaClient), активация Pro.
Pro — одноразовая покупка (безлимит по времени), trial — 1 резюме / 1 день.
"""
from __future__ import annotations

from datetime import UTC, datetime

from backend.app.config import Settings
from backend.app.yookassa import YooKassaClient
from core.billing import PRO, TRIAL, compute_trial_end
from core.storage.sql import SqlStorage


def _ensure_aware(dt: datetime) -> datetime:
    """Naive datetime считаем UTC."""
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def ensure_trial_subscription(storage: SqlStorage, now: datetime | None = None) -> dict:
    """Идемпотентно создать trial-подписку (если её ещё нет)."""
    sub = storage.load_subscription()
    if sub is not None:
        return sub
    started = _ensure_aware(now or datetime.now(UTC))
    storage.save_subscription(
        {
            "tier": TRIAL,
            "trial_started_at": started,
            "trial_ends_at": compute_trial_end(started, TRIAL),
            "pro_started_at": None,
            "pro_renews_at": None,
            "status": "active",
        }
    )
    return storage.load_subscription() or {}


def subscribe_pro(
    storage: SqlStorage,
    yk: YooKassaClient,
    settings: Settings,
    now: datetime | None = None,
) -> dict:
    """Создать платёж за Pro. Возвращает payment_id + confirmation_url.

    Идемпотентно: если Pro уже активна — возвращает текущее состояние.
    """
    sub = storage.load_subscription() or {}
    if sub.get("tier") == PRO and sub.get("status") == "active":
        return {"already_pro": True, "subscription": sub}
    payment = yk.create_payment(
        amount_rub=settings.pro_price_rub,
        description="JobHunter Pro — подписка",
        metadata={"user_id": storage.user_id, "purpose": "pro_subscription"},
        return_url=settings.billing_return_url,
    )
    confirmation = payment.get("confirmation") or {}
    return {
        "payment_id": payment.get("id"),
        "amount_rub": settings.pro_price_rub,
        "status": payment.get("status"),
        "confirmation_url": confirmation.get("return_url"),
    }


def activate_pro(storage: SqlStorage, now: datetime | None = None) -> dict:
    """Активировать Pro (одноразовая покупка, безлимит по времени)."""
    now = _ensure_aware(now or datetime.now(UTC))
    sub = storage.load_subscription() or {}
    storage.save_subscription(
        {
            **sub,
            "tier": PRO,
            "status": "active",
            "pro_started_at": sub.get("pro_started_at") or now,
            "pro_renews_at": None,
        }
    )
    return storage.load_subscription() or {}
