"""Тесты ядра биллинга (core.billing): тарифы, статус подписки, проверки лимитов.

Чистая логика без БД: фиксированный now, dict-подписки.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from core.billing import (
    PRO,
    TRIAL,
    can_apply,
    can_create_resume,
    can_run_cycle,
    compute_trial_end,
    get_tier,
    subscription_active,
)

NOW = datetime(2026, 12, 25, 12, 0, 0)


def _trial(ends_offset_days: float = 1.0) -> dict:
    return {
        "tier": TRIAL,
        "trial_started_at": NOW - timedelta(days=0),
        "trial_ends_at": NOW + timedelta(days=ends_offset_days),
        "status": "active",
    }


def _pro(status: str = "active") -> dict:
    return {
        "tier": PRO,
        "pro_started_at": NOW - timedelta(days=1),
        "status": status,
    }


# ------------------------------------------------------------------ get_tier
def test_get_tier_defaults_to_trial():
    assert get_tier(None).name == TRIAL
    assert get_tier("").name == TRIAL
    assert get_tier("unknown").name == TRIAL


def test_get_tier_known():
    assert get_tier("trial").name == TRIAL
    assert get_tier("pro").name == PRO


def test_tier_limits():
    assert get_tier(TRIAL).max_resumes == 1
    assert get_tier(TRIAL).trial_days == 1
    assert get_tier(PRO).max_resumes == 10
    assert get_tier(PRO).trial_days is None


# ------------------------------------------------------------------ compute_trial_end
def test_compute_trial_end_trial():
    start = datetime(2026, 12, 1, 9, 0, 0)
    assert compute_trial_end(start, TRIAL) == start + timedelta(days=1)


def test_compute_trial_end_pro_is_start():
    start = datetime(2026, 12, 1, 9, 0, 0)
    assert compute_trial_end(start, PRO) == start


# ------------------------------------------------------------------ subscription_active
def test_subscription_active_none_is_false():
    assert subscription_active(None, NOW) is False


def test_trial_active_before_end():
    assert subscription_active(_trial(ends_offset_days=1.0), NOW) is True


def test_trial_expired_after_end():
    assert subscription_active(_trial(ends_offset_days=-1.0), NOW) is False


def test_trial_without_end_is_inactive():
    sub = _trial()
    sub["trial_ends_at"] = None
    assert subscription_active(sub, NOW) is False


def test_pro_active_by_status():
    assert subscription_active(_pro("active"), NOW) is True


def test_pro_expired_by_status():
    assert subscription_active(_pro("expired"), NOW) is False


# ------------------------------------------------------------------ can_create_resume
def test_can_create_resume_inactive():
    ok, reason = can_create_resume(_trial(ends_offset_days=-1.0), 0, NOW)
    assert ok is False
    assert reason


def test_trial_can_create_first_resume():
    ok, reason = can_create_resume(_trial(), 0, NOW)
    assert ok is True
    assert reason == ""


def test_trial_cannot_create_second_resume():
    ok, reason = can_create_resume(_trial(), 1, NOW)
    assert ok is False
    assert "1" in reason


def test_pro_can_create_up_to_limit():
    ok, _ = can_create_resume(_pro(), 9, NOW)
    assert ok is True


def test_pro_cannot_exceed_limit():
    ok, reason = can_create_resume(_pro(), 10, NOW)
    assert ok is False
    assert "10" in reason


# ------------------------------------------------------------------ can_run_cycle
def test_can_run_cycle_inactive():
    ok, reason = can_run_cycle(_trial(ends_offset_days=-1.0), NOW)
    assert ok is False
    assert reason


def test_can_run_cycle_active():
    ok, reason = can_run_cycle(_trial(), NOW)
    assert ok is True
    assert reason == ""


def test_can_run_cycle_pro():
    ok, _ = can_run_cycle(_pro(), NOW)
    assert ok is True


# ------------------------------------------------------------------ can_apply
def test_can_apply_inactive():
    ok, reason = can_apply(_trial(ends_offset_days=-1.0), NOW)
    assert ok is False
    assert reason


def test_can_apply_active():
    ok, reason = can_apply(_trial(), NOW)
    assert ok is True
    assert reason == ""


def test_can_apply_pro():
    ok, _ = can_apply(_pro(), NOW)
    assert ok is True
