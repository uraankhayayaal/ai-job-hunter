"""REST API: фоновые джобы (циклы) — запуск, список, SSE-прогресс, retry.

Состояние — в Postgres (jobs/job_events) через core.jobs.JobStore (изоляция по
user_id). Выполнение — in-process JobRunner (app.state.runner) или Celery-
воркер (runner_mode=celery, этап 9 инкремент 9). SSE читает job_events;
reconnect — по Last-Event-ID. В celery-режиме события дополнительно приходят
nudge через шину (app.state.events_bus, Redis pub/sub) — без шины/при сбое
SSE опрашивает БД (события не теряются).
"""
from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse

from backend.app.db import get_engine
from backend.app.deps import get_current_user, get_user_storage
from backend.app.errors import ApiError
from backend.app.events_bus import EventSubscription
from backend.app.limits import enforce_can_run_cycle
from backend.app.models import User
from backend.app.schemas.data import StartJobRequest
from core.jobs import (
    TERMINAL_STATUSES,
    JobError,
    JobStore,
)
from core.storage.sql import SqlStorage

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/jobs", tags=["jobs"])

TERMINAL_EVENT_TYPES = ("done", "failed", "needs_captcha")
_POLL_SECONDS = 1.0


def get_user_job_store(user: User = Depends(get_current_user)) -> JobStore:
    """JobStore текущего пользователя (общий engine, изоляция по user_id)."""
    return JobStore(get_engine(), user.id)


def _check_billing(storage: SqlStorage) -> None:
    """Биллинг (этап 9): запуск/повтор цикла — только при активной подписке
    (self-host — безлимит)."""
    ok, reason = enforce_can_run_cycle(storage, datetime.now(UTC))
    if not ok:
        raise ApiError("billing_required", reason, 402)


def job_to_api(job: dict) -> dict:
    return {
        "id": job["id"],
        "type": job["type"],
        "status": job["status"],
        "attempt": job["attempt"],
        "max_attempts": job["max_attempts"],
        "current_step": job["current_step"],
        "params": job["params"],
        "result": job["result"],
        "error": job["error"],
        "created_at": job["created_at"].isoformat() if job["created_at"] else None,
        "started_at": job["started_at"].isoformat() if job["started_at"] else None,
        "finished_at": job["finished_at"].isoformat() if job["finished_at"] else None,
    }


def _format_sse(ev: dict) -> str:
    data = json.dumps(ev.get("data") or {}, ensure_ascii=False)
    return f"id: {ev['id']}\nevent: {ev['event_type']}\ndata: {data}\n\n"


@router.post("", status_code=202)
def start_job(
    body: StartJobRequest,
    request: Request,
    store: JobStore = Depends(get_user_job_store),
    storage: SqlStorage = Depends(get_user_storage),
) -> dict:
    _check_billing(storage)
    if store.has_active_job():
        raise ApiError("conflict", "уже есть активный цикл", 409)
    params: dict = {}
    if body.resumes is not None:
        params["resumes"] = body.resumes
    if body.top is not None:
        params["top"] = body.top
    job_id = store.create_job(type=body.type, params=params or None)
    store.emit_event(job_id, "created")
    request.app.state.runner.submit(job_id)
    job = store.get_job(job_id)
    return job_to_api(job) if job else {}


@router.get("")
def list_jobs(
    store: JobStore = Depends(get_user_job_store),
    limit: int = Query(50, ge=1, le=200),
) -> dict:
    items = store.list_jobs(limit=limit)
    return {"items": [job_to_api(j) for j in items], "total": len(items)}


@router.get("/{job_id}")
def get_job(
    job_id: int,
    store: JobStore = Depends(get_user_job_store),
) -> dict:
    job = store.get_job(job_id)
    if job is None:
        raise ApiError("not_found", f"джоб {job_id} не найден", 404)
    return job_to_api(job)


@router.get("/{job_id}/events")
async def job_events(
    job_id: int,
    request: Request,
    store: JobStore = Depends(get_user_job_store),
) -> StreamingResponse:
    job = store.get_job(job_id)
    if job is None:
        raise ApiError("not_found", f"джоб {job_id} не найден", 404)

    raw_last = request.headers.get("Last-Event-ID", "0")
    try:
        after_id = int(raw_last)
    except ValueError:
        after_id = 0

    # Шина событий (этап 9, инкремент 9): celery-режим — Redis pub/sub (nudge
    # от воркера), process-режим — NullBus (опрос БД). Сбой шины — фолбэк в
    # опрос; события не теряются (источник истины — job_events).
    bus = getattr(request.app.state, "events_bus", None)
    sub: EventSubscription | None = None
    if bus is not None:
        sub = bus.subscribe()
        try:
            await sub.start()
        except Exception:  # noqa: BLE001 — шина не критична для SSE
            logger.warning(
                "SSE джоба %s: не удалось подписаться на шину — опрос БД",
                job_id, exc_info=True,
            )
            await sub.close()
            sub = None

    async def generate() -> AsyncIterator[str]:
        nonlocal after_id
        try:
            while True:
                if await request.is_disconnected():
                    break
                events = store.get_events(job_id, after_id=after_id)
                for ev in events:
                    after_id = ev["id"]
                    yield _format_sse(ev)
                    if ev["event_type"] in TERMINAL_EVENT_TYPES:
                        return
                cur = store.get_job(job_id)
                if cur is not None and cur["status"] in TERMINAL_STATUSES and not events:
                    return
                if sub is not None:
                    try:
                        await sub.wait(job_id, _POLL_SECONDS)
                    except Exception:  # noqa: BLE001 — фолбэк в опрос
                        await asyncio.sleep(_POLL_SECONDS)
                else:
                    await asyncio.sleep(_POLL_SECONDS)
        finally:
            if sub is not None:
                await sub.close()

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/{job_id}/retry")
def retry_job(
    job_id: int,
    request: Request,
    store: JobStore = Depends(get_user_job_store),
) -> dict:
    job = store.get_job(job_id)
    if job is None:
        raise ApiError("not_found", f"джоб {job_id} не найден", 404)
    if job["status"] not in ("failed", "needs_captcha"):
        raise ApiError(
            "conflict", f"нельзя повторить из статуса {job['status']!r}", 409
        )
    if store.has_active_job():
        raise ApiError("conflict", "уже есть активный цикл", 409)
    try:
        updated = store.retry(job_id)
    except JobError as e:
        raise ApiError("conflict", str(e), 409) from e
    request.app.state.runner.submit(job_id)
    return job_to_api(updated)
