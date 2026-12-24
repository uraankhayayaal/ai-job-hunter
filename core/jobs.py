"""State machine job runner (Postgres, SQLAlchemy Core).

Джобы изолированы по user_id. Состояния:
  pending -> running -> done | failed | needs_captcha
  failed | needs_captcha -> pending (retry, attempt < max_attempts)

Атомарные переходы через conditional UPDATE (WHERE id AND status==current);
rowcount==0 -> конфликт (JobError). События пишутся в job_events (SSE).
Один активный джоб (pending/running) на пользователя — проверяет вызывающий.
"""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import and_, func, insert, select, update
from sqlalchemy.engine import Engine

from core.sql_schema import job_events, jobs


class JobError(Exception):
    """Ошибка джоба: невалидный переход, не найден, лимит, конфликт."""


ACTIVE_STATUSES = ("pending", "running")
TERMINAL_STATUSES = ("done", "failed", "needs_captcha")
ALL_STATUSES = ACTIVE_STATUSES + TERMINAL_STATUSES

_ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "pending": frozenset({"running"}),
    "running": frozenset({"done", "failed", "needs_captcha"}),
    "done": frozenset(),
    "failed": frozenset(),
    "needs_captcha": frozenset(),
}


def _now() -> datetime:
    return datetime.now(UTC)


class JobStore:
    """Операции над jobs/job_events для одного user_id."""

    def __init__(self, engine: Engine, user_id: int):
        self.engine = engine
        self.user_id = int(user_id)

    # ------------------------------------------------------------- создание
    def create_job(self, type: str = "cycle", params: dict | None = None) -> int:
        with self.engine.begin() as conn:
            res = conn.execute(
                insert(jobs).values(
                    user_id=self.user_id,
                    type=type,
                    status="pending",
                    params=params,
                )
            )
            key = res.inserted_primary_key
            if key is None:
                raise JobError("не удалось получить id созданного джоба")
            return int(key[0])

    # ------------------------------------------------------------- чтение
    def get_job(self, job_id: int) -> dict | None:
        stmt = select(jobs).where(
            and_(jobs.c.id == job_id, jobs.c.user_id == self.user_id)
        )
        with self.engine.connect() as conn:
            row = conn.execute(stmt).mappings().first()
        return dict(row) if row is not None else None

    def list_jobs(self, limit: int = 50) -> list[dict]:
        stmt = (
            select(jobs)
            .where(jobs.c.user_id == self.user_id)
            .order_by(jobs.c.id.desc())
            .limit(limit)
        )
        with self.engine.connect() as conn:
            rows = conn.execute(stmt).mappings().all()
        return [dict(r) for r in rows]

    def has_active_job(self) -> bool:
        stmt = select(func.count()).select_from(jobs).where(
            and_(jobs.c.user_id == self.user_id, jobs.c.status.in_(ACTIVE_STATUSES))
        )
        with self.engine.connect() as conn:
            return bool(conn.execute(stmt).scalar_one())

    def active_job(self) -> dict | None:
        stmt = (
            select(jobs)
            .where(
                and_(
                    jobs.c.user_id == self.user_id,
                    jobs.c.status.in_(ACTIVE_STATUSES),
                )
            )
            .order_by(jobs.c.id.desc())
            .limit(1)
        )
        with self.engine.connect() as conn:
            row = conn.execute(stmt).mappings().first()
        return dict(row) if row is not None else None

    # ------------------------------------------------------------- переходы
    def transition(self, job_id: int, status: str, **fields: Any) -> dict:
        """Перевести джоб в status (по state machine). Атомарно (conditional UPDATE)."""
        if status not in ALL_STATUSES:
            raise JobError(f"неизвестный статус: {status!r}")
        job = self.get_job(job_id)
        if job is None:
            raise JobError(f"джоб {job_id} не найден")
        cur = job["status"]
        if status not in _ALLOWED_TRANSITIONS.get(cur, frozenset()):
            raise JobError(f"невалидный переход: {cur} -> {status}")
        data: dict[str, Any] = {"status": status, **fields}
        if status == "running" and "started_at" not in data:
            data["started_at"] = _now()
        if status in TERMINAL_STATUSES and "finished_at" not in data:
            data["finished_at"] = _now()
        with self.engine.begin() as conn:
            res = conn.execute(
                update(jobs)
                .where(and_(jobs.c.id == job_id, jobs.c.status == cur))
                .values(**data)
            )
            if res.rowcount == 0:
                raise JobError(f"конфликт перехода: джоб {job_id} (ожидалось {cur})")
        return self.get_job(job_id)  # type: ignore[return-value]

    # ------------------------------------------------------------- события
    def emit_event(self, job_id: int, event_type: str, data: dict | None = None) -> int:
        with self.engine.begin() as conn:
            res = conn.execute(
                insert(job_events).values(
                    job_id=job_id, event_type=event_type, data=data
                )
            )
            key = res.inserted_primary_key
            if key is None:
                raise JobError("не удалось получить id события")
            return int(key[0])

    def get_events(self, job_id: int, after_id: int = 0) -> list[dict]:
        stmt = (
            select(job_events)
            .where(and_(job_events.c.job_id == job_id, job_events.c.id > after_id))
            .order_by(job_events.c.id.asc())
        )
        with self.engine.connect() as conn:
            rows = conn.execute(stmt).mappings().all()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------- шаг
    def set_current_step(self, job_id: int, step: str) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                update(jobs).where(jobs.c.id == job_id).values(current_step=step)
            )

    # ------------------------------------------------------------- retry
    def retry(self, job_id: int) -> dict:
        """Повторить упавший/капченый джоб (attempt < max_attempts) -> pending."""
        job = self.get_job(job_id)
        if job is None:
            raise JobError(f"джоб {job_id} не найден")
        if job["status"] not in ("failed", "needs_captcha"):
            raise JobError(f"нельзя повторить из статуса {job['status']!r}")
        if job["attempt"] >= job["max_attempts"]:
            raise JobError(
                f"лимит повторов исчерпан: {job['attempt']}/{job['max_attempts']}"
            )
        next_attempt = int(job["attempt"]) + 1
        with self.engine.begin() as conn:
            res = conn.execute(
                update(jobs)
                .where(
                    and_(
                        jobs.c.id == job_id,
                        jobs.c.status.in_(("failed", "needs_captcha")),
                        jobs.c.attempt < jobs.c.max_attempts,
                    )
                )
                .values(
                    status="pending",
                    attempt=next_attempt,
                    error=None,
                    current_step=None,
                    started_at=None,
                    finished_at=None,
                )
            )
            if res.rowcount == 0:
                raise JobError(f"конфликт retry: джоб {job_id}")
            conn.execute(
                insert(job_events).values(
                    job_id=job_id,
                    event_type="retry",
                    data={"attempt": next_attempt},
                )
            )
        return self.get_job(job_id)  # type: ignore[return-value]

    # ------------------------------------------------------------- финиш
    def finish(
        self,
        job_id: int,
        status: str,
        *,
        result: dict | None = None,
        error: str | None = None,
        event_data: dict | None = None,
    ) -> dict:
        """Атомарно: переход в терминальный статус + терминальное событие.

        event_data — дополнительные поля терминального события (например,
        attempt/final для failed).
        """
        if status not in TERMINAL_STATUSES:
            raise JobError(f"finish требует терминальный статус, получен {status!r}")
        job = self.get_job(job_id)
        if job is None:
            raise JobError(f"джоб {job_id} не найден")
        cur = job["status"]
        if status not in _ALLOWED_TRANSITIONS.get(cur, frozenset()):
            raise JobError(f"невалидный переход: {cur} -> {status}")
        data: dict[str, Any] = {"status": status, "finished_at": _now()}
        if result is not None:
            data["result"] = result
        if error is not None:
            data["error"] = error
        ev_data: dict[str, Any] = {}
        if result is not None:
            ev_data["result"] = result
        if error is not None:
            ev_data["error"] = error
        if event_data:
            ev_data.update(event_data)
        with self.engine.begin() as conn:
            res = conn.execute(
                update(jobs)
                .where(and_(jobs.c.id == job_id, jobs.c.status == cur))
                .values(**data)
            )
            if res.rowcount == 0:
                raise JobError(f"конфликт finish: джоб {job_id} (ожидалось {cur})")
            conn.execute(
                insert(job_events).values(
                    job_id=job_id, event_type=status, data=ev_data
                )
            )
        return self.get_job(job_id)  # type: ignore[return-value]
