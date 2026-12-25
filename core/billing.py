"""Ядро биллинга: тарифы (лимиты), состояние подписки, проверки лимитов.

SaaS-надстройка (open-core): не требуется для self-host — отключается
флагом BILLING_ENABLED=false (владелец безлимитен).

Чистая логика без БД/FastAPI: принимает dict подписки и возвращает решения.
Тарифы (лимиты): trial (1 резюме, 1 день) / pro (10 резюме, безлимит).
Цена — не здесь (SaaS-слой, backend/app/config.py): ядро знает только лимиты.

Форма подписки (dict, совпадает с колонками таблицы subscription):
    {tier, trial_started_at, trial_ends_at, pro_started_at, pro_renews_at,
     status, created_at, updated_at}
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

TRIAL = "trial"
PRO = "pro"
DEFAULT_TIER = TRIAL


@dataclass(frozen=True)
class TierLimits:
    """Лимиты тарифа (без цены: цена — в SaaS-слое)."""

    name: str
    max_resumes: int
    trial_days: int | None  # None = безлимит (pro)


TIERS: dict[str, TierLimits] = {
    TRIAL: TierLimits(TRIAL, max_resumes=1, trial_days=1),
    PRO: TierLimits(PRO, max_resumes=10, trial_days=None),
}


def get_tier(name: str | None) -> TierLimits:
    """Лимиты тарифа по имени (неизвестный/None -> trial)."""
    return TIERS.get(name or DEFAULT_TIER, TIERS[DEFAULT_TIER])


def compute_trial_end(started_at: datetime, tier: str | None = DEFAULT_TIER) -> datetime:
    """Конец триала: started_at + trial_days дней (для pro — started_at)."""
    days = get_tier(tier).trial_days or 0
    return started_at + timedelta(days=days)


def subscription_active(sub: dict | None, now: datetime) -> bool:
    """Подписка активна? trial — до trial_ends_at; pro — status == 'active'."""
    if sub is None:
        return False
    tier = sub.get("tier") or DEFAULT_TIER
    if tier == PRO:
        return sub.get("status") == "active"
    ends = sub.get("trial_ends_at")
    if ends is None:
        return False
    return now < ends


def can_create_resume(sub: dict | None, resume_count: int, now: datetime) -> tuple[bool, str]:
    """Можно создать ещё один слот резюме? (активна + count < max_resumes)."""
    if sub is None or not subscription_active(sub, now):
        return False, "подписка неактивна — продлите"
    limit = get_tier(sub.get("tier")).max_resumes
    if resume_count >= limit:
        return False, f"лимит резюме по тарифу исчерпан ({limit})"
    return True, ""


def can_run_cycle(sub: dict | None, now: datetime) -> tuple[bool, str]:
    """Можно запустить цикл? (подписка активна)."""
    if not subscription_active(sub, now):
        return False, "подписка неактивна — продлите"
    return True, ""


def can_apply(sub: dict | None, now: datetime) -> tuple[bool, str]:
    """Можно откликнуться? (подписка активна)."""
    if not subscription_active(sub, now):
        return False, "подписка неактивна — продлите"
    return True, ""
