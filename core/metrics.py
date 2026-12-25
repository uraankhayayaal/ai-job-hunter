"""Мониторинг (этап 9, секция 3): метрики событий системы (SQLAlchemy Core).

Append-only журнал system_events: частота капч, ошибки источников
(hh/habr/getmatch/browser), исходы джобов. MetricsStore — запись событий и
агрегация (суммы по типу/источнику за окно, последние события, счётчик для
алертов). Чистый SQLAlchemy Core: без FastAPI, без PII (только error-строки
и имена источников).
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, insert, select
from sqlalchemy.engine import Engine

from core.sql_schema import system_events

# Канонические типы событий (event_type в system_events).
EVENT_CAPTCHA = "captcha"
EVENT_SOURCE_ERROR = "source_error"
EVENT_JOB_DONE = "job_done"
EVENT_JOB_FAILED = "job_failed"
EVENT_ALERT_SENT = "alert_sent"
# Сессия hh.ru истекла — требуется повторный логин (уведомление в ЛК, этап 4).
EVENT_RELOGIN = "relogin_required"
# Давление по RAM (проценты выше порога) — алерт пула браузеров (этап 4/9).
EVENT_RAM_PRESSURE = "ram_pressure"

# Префиксы error-сообщений источников → каноническое имя (для атрибуции
# top-level исключений, когда источник не передан явно).
_SOURCE_PREFIXES: tuple[tuple[str, str], ...] = (
    ("hh.ru", "hh"),
    ("career.habr.com", "habr"),
    ("getmatch.ru", "getmatch"),
    ("browser pool", "browser"),
    ("CDP", "browser"),
)


class MetricsError(Exception):
    """Ошибка записи/чтения метрик."""


def _now() -> datetime:
    return datetime.now(UTC)


def source_from_error(message: str) -> str | None:
    """Каноническое имя источника по префиксу error-сообщения (None — неизвестно)."""
    for prefix, name in _SOURCE_PREFIXES:
        if message.startswith(prefix):
            return name
    return None


class MetricsStore:
    """Запись и агрегация событий system_events (общий engine, без user_id-изоляции)."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    # ------------------------------------------------------------- запись
    def record(
        self,
        event_type: str,
        *,
        source: str | None = None,
        user_id: int | None = None,
        detail: dict[str, Any] | None = None,
    ) -> int:
        """Записать событие; вернуть его id."""
        with self.engine.begin() as conn:
            res = conn.execute(
                insert(system_events).values(
                    event_type=event_type,
                    source=source,
                    user_id=user_id,
                    detail=detail,
                )
            )
            key = res.inserted_primary_key
            if key is None:
                raise MetricsError("не удалось получить id созданного события")
            return int(key[0])

    # ------------------------------------------------------------- чтение
    def summary(self, window_minutes: int = 60) -> dict[str, Any]:
        """Агрегация за окно: суммы по типу и по (источник, тип)."""
        cutoff = _now() - timedelta(minutes=window_minutes)
        with self.engine.connect() as conn:
            totals_rows = conn.execute(
                select(system_events.c.event_type, func.count())
                .where(system_events.c.created_at >= cutoff)
                .group_by(system_events.c.event_type)
            ).all()
            by_source_rows = conn.execute(
                select(
                    system_events.c.source,
                    system_events.c.event_type,
                    func.count(),
                )
                .where(system_events.c.created_at >= cutoff)
                .group_by(system_events.c.source, system_events.c.event_type)
            ).all()
        totals = {str(row[0]): int(row[1]) for row in totals_rows}
        by_source: dict[str, dict[str, int]] = {}
        for source, event_type, count in by_source_rows:
            key = source or "unknown"
            by_source.setdefault(key, {})[str(event_type)] = int(count)
        return {
            "window_minutes": window_minutes,
            "totals": totals,
            "by_source": by_source,
            "generated_at": _now().isoformat(),
        }

    def recent(self, limit: int = 50) -> list[dict[str, Any]]:
        """Последние события (по убыванию времени/id)."""
        stmt = (
            select(system_events)
            .order_by(system_events.c.created_at.desc(), system_events.c.id.desc())
            .limit(limit)
        )
        with self.engine.connect() as conn:
            rows = conn.execute(stmt).mappings().all()
        return [dict(r) for r in rows]

    def count_in_window(
        self, event_type: str, source: str | None, window_minutes: int
    ) -> int:
        """Счётчик событий (event_type, source) за окно — для алертов.

        source=None — события с NULL-источником (не определён).
        """
        cutoff = _now() - timedelta(minutes=window_minutes)
        stmt = (
            select(func.count())
            .select_from(system_events)
            .where(
                system_events.c.event_type == event_type,
                system_events.c.created_at >= cutoff,
            )
        )
        if source is None:
            stmt = stmt.where(system_events.c.source.is_(None))
        else:
            stmt = stmt.where(system_events.c.source == source)
        with self.engine.connect() as conn:
            return int(conn.execute(stmt).scalar_one())
