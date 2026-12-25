"""Применение лимитов тарифа (этап 9) с учётом режима развёртывания.

SaaS (billing_enabled=true, дефолт): лимиты trial/pro из core.billing.
Self-host (billing_enabled=false, open-core): владелец системы не ограничен
тарифом — платёжный шлюз не используется, все проверки пропущены.
"""
from __future__ import annotations

from datetime import datetime

from backend.app.config import get_settings
from core.billing import can_apply, can_create_resume, can_run_cycle
from core.storage.sql import SqlStorage


def _billing_enabled() -> bool:
    return get_settings().billing_enabled


def enforce_can_create_resume(
    storage: SqlStorage, resume_count: int, now: datetime
) -> tuple[bool, str]:
    """Можно создать новый слот резюме? (self-host — безлимит)."""
    if not _billing_enabled():
        return True, ""
    return can_create_resume(storage.load_subscription(), resume_count, now)


def enforce_can_run_cycle(storage: SqlStorage, now: datetime) -> tuple[bool, str]:
    """Можно запустить/повторить цикл? (self-host — безлимит)."""
    if not _billing_enabled():
        return True, ""
    return can_run_cycle(storage.load_subscription(), now)


def enforce_can_apply(storage: SqlStorage, now: datetime) -> tuple[bool, str]:
    """Можно откликнуться на вакансию? (self-host — безлимит)."""
    if not _billing_enabled():
        return True, ""
    return can_apply(storage.load_subscription(), now)
