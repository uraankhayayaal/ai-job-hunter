"""Сервис биллинга: trial при регистрации, оплата Pro (ЮKassa), топ-апы токенов, webhook.

Ядро лимитов — core/billing.py; здесь только оркестрация: чтение/запись
подписки (SqlStorage), создание платежа (YooKassaClient), активация Pro,
начисление токенов LLM (trial/pro/топ-апы). Pro — одноразовая покупка
(безлимит по времени), trial — 1 резюме / 1 день. Обработка webhook
идемпотентна по payment_id (processed_payments): ретраи шлюза не дублируют
начисления.
"""
from __future__ import annotations

from datetime import UTC, datetime

from backend.app.config import Settings, TokenPackage, get_settings
from backend.app.yookassa import YooKassaClient
from core.billing import PRO, TRIAL, compute_trial_end
from core.storage.sql import SqlStorage


def _ensure_aware(dt: datetime) -> datetime:
    """Naive datetime считаем UTC."""
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def ensure_trial_subscription(
    storage: SqlStorage,
    now: datetime | None = None,
    settings: Settings | None = None,
) -> dict:
    """Идемпотентно создать trial-подписку (если её ещё нет).

    При первом создании начисляет trial-токены (settings.trial_token_grant).
    """
    settings = settings or get_settings()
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
    storage.add_tokens(settings.trial_token_grant)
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


def activate_pro(
    storage: SqlStorage,
    now: datetime | None = None,
    settings: Settings | None = None,
) -> dict:
    """Активировать Pro (одноразовая покупка, безлимит по времени).

    При переходе с trial на Pro начисляет pro-токены (settings.pro_token_grant);
    повторная активация токены не дублирует.
    """
    settings = settings or get_settings()
    now = _ensure_aware(now or datetime.now(UTC))
    sub = storage.load_subscription() or {}
    was_pro = sub.get("tier") == PRO
    storage.save_subscription(
        {
            **sub,
            "tier": PRO,
            "status": "active",
            "pro_started_at": sub.get("pro_started_at") or now,
            "pro_renews_at": None,
        }
    )
    if not was_pro:
        storage.add_tokens(settings.pro_token_grant)
    return storage.load_subscription() or {}


# --- топ-апы токенов (этап 9, инкремент 3) ---
def find_package(settings: Settings, package_id: str) -> TokenPackage | None:
    """Пакет токенов по id (None, если не найден)."""
    for pkg in settings.token_packages:
        if pkg.id == package_id:
            return pkg
    return None


def subscribe_tokens(
    storage: SqlStorage,
    yk: YooKassaClient,
    settings: Settings,
    package_id: str,
) -> dict:
    """Создать платёж за пакет токенов (топ-ап). Возвращает payment_id + confirmation_url.

    Неизвестный пакет → ValueError (роутер отдаёт 400 unknown_package).
    """
    pkg = find_package(settings, package_id)
    if pkg is None:
        raise ValueError(f"неизвестный пакет токенов: {package_id}")
    payment = yk.create_payment(
        amount_rub=pkg.price_rub,
        description=f"JobHunter — токены LLM ({pkg.id})",
        metadata={
            "user_id": storage.user_id,
            "purpose": "token_topup",
            "package_id": pkg.id,
            "tokens": pkg.tokens,
        },
        return_url=settings.billing_return_url,
    )
    confirmation = payment.get("confirmation") or {}
    return {
        "payment_id": payment.get("id"),
        "package_id": pkg.id,
        "tokens": pkg.tokens,
        "amount_rub": pkg.price_rub,
        "status": payment.get("status"),
        "confirmation_url": confirmation.get("return_url"),
    }


def handle_payment_succeeded(
    storage: SqlStorage,
    payment_id: str | None,
    metadata: dict,
    now: datetime | None = None,
    settings: Settings | None = None,
) -> dict:
    """Обработать успешный платёж (webhook): идемпотентно по payment_id.

    pro_subscription → activate_pro; token_topup → add_tokens (объём из
    metadata платежа). Повторная доставка того же события не начисляет
    повторно (дедуп processed_payments). Значения metadata ЮKassa приходят
    строками — приводим к int defensively.
    """
    settings = settings or get_settings()
    if payment_id and storage.is_payment_processed(payment_id):
        return {"skipped": True, "reason": "already_processed"}
    purpose = metadata.get("purpose")
    if purpose == "pro_subscription":
        activate_pro(storage, now=now, settings=settings)
    elif purpose == "token_topup":
        raw_tokens = metadata.get("tokens")
        if isinstance(raw_tokens, int):
            tokens = raw_tokens
        elif isinstance(raw_tokens, str):
            try:
                tokens = int(raw_tokens)
            except ValueError:
                tokens = 0
        else:
            tokens = 0
        if tokens > 0:
            storage.add_tokens(tokens)
    if payment_id:
        storage.mark_payment_processed(payment_id, str(purpose or ""))
    return {"skipped": False, "purpose": purpose}
