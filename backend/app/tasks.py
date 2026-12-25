"""Celery-задачи: выполнение джобов в воркере (этап 9, инкремент 9).

Состояние джоба — в Postgres (jobs/job_events): задача всегда «успешна» с
точки зрения Celery, исход джоба (done/failed/needs_captcha) — в БД. SSE-
события дублируются в Redis pub/sub (nudge) — см. events_bus.py.
"""
from __future__ import annotations

from backend.app.celery_app import celery_app
from backend.app.runner import default_cycle_fn, execute_job


@celery_app.task(name="jobs.run_job")
def run_job(job_id: int) -> dict:
    """Выполнить джоб: execute_job (общая логика раннера) + dispose пула."""
    from backend.app.db import get_engine

    engine = get_engine()
    try:
        execute_job(engine, job_id, cycle_fn=default_cycle_fn)
    finally:
        engine.dispose()
    return {"job_id": job_id}
