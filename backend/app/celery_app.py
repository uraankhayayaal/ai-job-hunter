"""Celery-приложение: очередь джобов на Redis (этап 9, инкремент 9).

Брокер — Redis (redis_url из настроек). Задача: jobs.run_job
(backend/app/tasks.py) — выполнение джоба в воркере; состояние джоба — в
Postgres (jobs/job_events), воркер и API-процессы не делят ничего, кроме БД.

Запуск воркера: celery -A backend.app.celery_app worker (docker-compose.yml,
сервис worker; entrypoint.sh с CELERY_WORKER=1). Миграции схемы выполняет
сервис api — воркер стартует после healthy api.
"""
from __future__ import annotations

from celery import Celery

from backend.app.config import get_settings

_settings = get_settings()

celery_app = Celery(
    "ai_job_hunter",
    broker=_settings.redis_url,
    include=["backend.app.tasks"],
)
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    # не перехватывать root-логгер (своё логирование — в backend.app.main)
    worker_hijack_root_logger=False,
    broker_connection_retry_on_startup=True,
)
