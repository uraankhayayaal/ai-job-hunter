"""Privacy-аналитика (self-hosted, без PII).

События — только event_type + path: без IP, cookie, user_id. Счётчик
просмотров/CTA для лэндинга и онбординга. Запись — append-only (INSERT),
агрегация — по created_at.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, insert, select
from sqlalchemy.engine import Engine

from core.sql_schema import analytics_events

# Допустимые типы событий (закрытый список — защита от мусора в БД).
ALLOWED_EVENT_TYPES = frozenset(
    {
        "page_view",
        "cta_click",
        "onboarding_step",
        "onboarding_complete",
        "faq_open",
    }
)


class AnalyticsError(Exception):
    """Ошибка аналитики: недопустимый тип события / путь."""


def _now() -> datetime:
    return datetime.now(UTC)


class AnalyticsStore:
    """Операции над analytics_events (append-only)."""

    def __init__(self, engine: Engine):
        self.engine = engine

    def record(self, event_type: str, path: str = "") -> int:
        """Записать событие; вернуть id строки.

        Валидация: event_type из ALLOWED_EVENT_TYPES, path не длиннее 512.
        """
        if event_type not in ALLOWED_EVENT_TYPES:
            raise AnalyticsError(f"недопустимый тип события: {event_type!r}")
        path = (path or "")[:512]
        with self.engine.begin() as conn:
            res = conn.execute(
                insert(analytics_events).values(
                    event_type=event_type,
                    path=path,
                    created_at=_now(),
                )
            )
            key = res.inserted_primary_key
            if key is None:
                raise AnalyticsError("не удалось получить id события")
            return int(key[0])

    def counts(self, days: int = 30) -> dict[str, int]:
        """Агрегат: количество событий по типам за последние `days` дней."""
        since = _now() - timedelta(days=days)
        with self.engine.connect() as conn:
            rows = conn.execute(
                select(
                    analytics_events.c.event_type,
                    func.count().label("n"),
                )
                .where(analytics_events.c.created_at >= since)
                .group_by(analytics_events.c.event_type)
            ).all()
        return {row[0]: int(row[1]) for row in rows}
