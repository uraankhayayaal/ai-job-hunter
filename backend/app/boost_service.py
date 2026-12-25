"""Ядро поднятия резюме (boost): кулдаун -> source.boost (CDP) -> запись в БД.

Явный API-вызов (этап 3, задача 2): поднятие делается только через
POST /resumes/{slot}/boost; кулдаун ручных поднятий обязателен.
`source` — injectable (в тестах — фейковый источник без CDP).

Порядок:
  1. проверка слота (R1/R2) и наличия записи резюме;
  2. кулдаун ручных поднятий (config resume.manual_boost_cooldown_hours);
  3. source.boost — CDP-поднятие на hh.ru (капча/ошибка => без записи в БД);
  4. upsert_resume(last_boosted_at=now) — фиксация времени поднятия.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from core.sources.base import (
    CaptchaError,
    ReloginRequiredError,
    SourceError,
    SourceNotSupported,
)
from core.storage.sql import SqlStorage


def _cooldown_hours(cfg: dict) -> float:
    """Кулдаун ручных поднятий (часы) из config; дефолт 7."""
    try:
        return float(cfg.get("resume", {}).get("manual_boost_cooldown_hours", 7))
    except (TypeError, ValueError):
        return 7.0


def _ensure_aware(dt: datetime) -> datetime:
    """Naive datetime считаем UTC."""
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def perform_boost(
    storage: SqlStorage,
    source: Any,
    cfg: dict,
    slot: str,
    now: datetime | None = None,
) -> dict:
    """Ядро поднятия резюме. Возвращает результат (dict), не бросает исключений.

    status: boosted | cooldown | needs_captcha | needs_relogin | unsupported
    | not_found | error.
    """
    slot = (slot or "").strip().upper()
    if slot not in ("R1", "R2"):
        msg = f"resume must be R1 or R2 (got {slot!r})"
        return {"status": "error", "error": msg, "errors": [msg]}

    rec = storage.load_resumes().get(slot)
    if rec is None:
        msg = f"слот резюме {slot} не найден"
        return {"status": "not_found", "error": msg, "errors": [msg]}

    now = _ensure_aware(now or datetime.now(UTC))

    # 1. кулдаун ручных поднятий (по last_boosted_at из БД)
    hours = _cooldown_hours(cfg)
    last = rec.get("last_boosted_at")
    if last is not None and hours > 0:
        last = _ensure_aware(last)
        delta = now - last
        if delta < timedelta(hours=hours):
            retry_after = last + timedelta(hours=hours)
            return {
                "status": "cooldown",
                "error": f"кулдаун ручных поднятий: {hours:g} ч",
                "last_boosted_at": last.isoformat(),
                "retry_after": retry_after.isoformat(),
                "errors": [],
            }

    # 2. CDP-поднятие (source — injectable)
    try:
        result = source.boost([slot])
    except SourceNotSupported as exc:
        return {"status": "unsupported", "error": str(exc), "errors": [str(exc)]}
    except CaptchaError as exc:
        return {
            "status": "needs_captcha",
            "stage": "captcha",
            "error": str(exc),
            "errors": [str(exc)],
        }
    except ReloginRequiredError as exc:
        # Сессия hh.ru истекла (до SourceError — подкласс): поднятие не
        # выполняется, пользователю — повторный логин (уведомление в ЛК).
        return {
            "status": "needs_relogin",
            "stage": "relogin",
            "error": str(exc),
            "errors": [str(exc)],
        }
    except SourceError as exc:
        return {"status": "error", "error": str(exc), "errors": [str(exc)]}

    per = result.get(slot) or {}
    if per.get("captcha"):
        return {
            "status": "needs_captcha",
            "stage": per.get("stage"),
            "error": "капча на hh.ru",
            "errors": ["капча на hh.ru"],
        }
    if not per.get("ok"):
        err = per.get("error") or "поднятие не выполнено"
        return {
            "status": "error",
            "error": err,
            "stage": per.get("stage"),
            "cooldown": per.get("cooldown"),
            "errors": [err],
        }

    # 3. фиксация времени поднятия в БД
    storage.upsert_resume(slot, last_boosted_at=now)
    return {
        "status": "boosted",
        "boosted_at": now.isoformat(),
        "evidence": per.get("evidence"),
        "errors": [],
    }
