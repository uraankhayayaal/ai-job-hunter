"""Тесты этапа 9, инкремент 9: горизонтальные воркеры (Celery + Redis).

execute_job (общая логика in-process раннера и Celery-воркера), JobRunner в
celery-режиме (диспетчеризация в run_job.delay), Celery-задача run_job
(eager mode, без брокера), шина событий (NullBus; RedisEventBus — интеграция
с Redis, skip если недоступен), SSE с шиной. Требуют Postgres (кроме unit
шин); пропускаются, если БД недоступна.
"""
from __future__ import annotations

import asyncio
import itertools
import os
import random
import threading
import time
import uuid
from collections.abc import Callable, Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from backend.app.events_bus import NullBus, RedisEventBus
from backend.app.main import create_app
from backend.app.models import Base
from backend.app.ratelimit import reset_auth_limiter
from backend.app.runner import JobRunner, execute_job
from core.jobs import TERMINAL_STATUSES, JobStore
from core.sources.base import CaptchaError, SourceError
from core.sql_schema import core_metadata


# ------------------------------------------------------------------ helpers
def _pg_url() -> str | None:
    host = os.environ.get("POSTGRES_HOST", "localhost")
    port = os.environ.get("POSTGRES_PORT", "5432")
    user = os.environ.get("POSTGRES_USER", "jobhunter")
    pwd = os.environ.get("POSTGRES_PASSWORD", "jobhunter")
    db = os.environ.get("POSTGRES_DB", "jobhunter_test")
    return f"postgresql+psycopg://{user}:{pwd}@{host}:{port}/{db}"


# Случайная база на процесс: тестовая БД персистентна, uid не должны
# коллизировать с остатками предыдущих прогонов.
_UID = itertools.count(random.randint(1_000_000, 9_999_999))


def _uid() -> int:
    return next(_UID)


def wait_terminal(store: JobStore, job_id: int, timeout: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = store.get_job(job_id)
        if job is not None and job["status"] in TERMINAL_STATUSES:
            return job
        time.sleep(0.02)
    pytest.fail(f"джоб {job_id} не достиг терминального статуса за {timeout}с")


# mock cycle_fn: Callable[[int, dict, Engine, OnStep], Any]
def fast_fn(user_id: int, params: dict, engine: Engine, on_step) -> dict:
    on_step("search", "R1", {"total": 3})
    return {"ok": True, "resumes": 1}


def captcha_fn(user_id: int, params: dict, engine: Engine, on_step) -> dict:
    on_step("search", "R1", {})
    raise CaptchaError("капча на hh.ru")


def source_err_fn(user_id: int, params: dict, engine: Engine, on_step) -> dict:
    raise SourceError("сбой источника")


def boom_fn(user_id: int, params: dict, engine: Engine, on_step) -> dict:
    raise ValueError("всё сломалось")


def make_blocking_fn(release: threading.Event) -> Callable:
    def fn(user_id: int, params: dict, engine: Engine, on_step) -> dict:
        release.wait(timeout=10)
        on_step("search", "R1", {})
        return {"ok": True}

    return fn


def _register(client: TestClient, password: str = "secret-pass-123") -> tuple[dict, int]:
    email = f"user_{uuid.uuid4().hex[:12]}@example.com"
    r = client.post("/auth/register", json={"email": email, "password": password})
    assert r.status_code == 201, r.text
    tokens = r.json()
    me = client.get("/auth/me", headers=_auth(tokens))
    assert me.status_code == 200, me.text
    return tokens, me.json()["id"]


def _auth(tokens: dict) -> dict:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


class _PollingSubscription:
    """Подписка-фейк: start/close — флага, wait — короткий сон + False (опрос)."""

    def __init__(self, bus: RecordingBus) -> None:
        self._bus = bus
        self.started = False

    async def start(self) -> None:
        self.started = True

    async def wait(self, job_id: int, timeout: float) -> bool:
        await asyncio.sleep(min(timeout, 0.05))
        return False

    async def close(self) -> None:
        self._bus.closed += 1


class RecordingBus:
    """Шина-фейк: записи publish'ей; подписка — опрос (как NullBus)."""

    def __init__(self) -> None:
        self.published: list[int] = []
        self.subscribed = 0
        self.closed = 0
        self._sub: _PollingSubscription | None = None

    def publish(self, job_id: int) -> None:
        self.published.append(job_id)

    def subscribe(self) -> _PollingSubscription:
        self.subscribed += 1
        self._sub = _PollingSubscription(self)
        return self._sub


class BrokenBus:
    """Шина, у которой publish падает: джоб не должен ломаться."""

    def publish(self, job_id: int) -> None:
        raise RuntimeError("redis down")

    def subscribe(self) -> _PollingSubscription:
        raise AssertionError("не должно вызываться")


# ------------------------------------------------------------------ фикстуры
@pytest.fixture
def pg_engine() -> Iterator[Engine]:
    url = _pg_url()
    if not url:
        pytest.skip("нет POSTGRES_* в окружении")
    engine = create_engine(url, future=True)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as e:  # noqa: BLE001 - любой сбой соединения -> skip
        engine.dispose()
        pytest.skip(f"Postgres недоступен: {e}")
    Base.metadata.create_all(engine)
    core_metadata.create_all(engine)
    reset_auth_limiter()
    yield engine
    engine.dispose()


# ================================================================ execute_job
def test_execute_job_success(pg_engine: Engine) -> None:
    uid = _uid()
    store = JobStore(pg_engine, uid)
    job_id = store.create_job()
    execute_job(pg_engine, job_id, cycle_fn=fast_fn)
    job = store.get_job(job_id)
    assert job is not None
    assert job["status"] == "done"
    assert job["result"] == {"ok": True, "resumes": 1}
    assert job["current_step"] == "R1:search"
    types = [e["event_type"] for e in store.get_events(job_id)]
    assert types == ["started", "search", "done"]


def test_execute_job_captcha(pg_engine: Engine) -> None:
    uid = _uid()
    store = JobStore(pg_engine, uid)
    job_id = store.create_job()
    execute_job(pg_engine, job_id, cycle_fn=captcha_fn)
    job = store.get_job(job_id)
    assert job is not None
    assert job["status"] == "needs_captcha"
    assert "капча" in (job["error"] or "")
    types = [e["event_type"] for e in store.get_events(job_id)]
    assert "needs_captcha" in types


def test_execute_job_source_error(pg_engine: Engine) -> None:
    uid = _uid()
    store = JobStore(pg_engine, uid)
    job_id = store.create_job()
    execute_job(pg_engine, job_id, cycle_fn=source_err_fn)
    job = store.get_job(job_id)
    assert job is not None
    assert job["status"] == "failed"
    events = store.get_events(job_id)
    failed_ev = next(e for e in events if e["event_type"] == "failed")
    assert failed_ev["data"]["attempt"] == 1
    assert failed_ev["data"]["final"] is False


def test_execute_job_unexpected_error(pg_engine: Engine) -> None:
    uid = _uid()
    store = JobStore(pg_engine, uid)
    job_id = store.create_job()
    execute_job(pg_engine, job_id, cycle_fn=boom_fn)
    job = store.get_job(job_id)
    assert job is not None
    assert job["status"] == "failed"
    assert "непредвиденная" in (job["error"] or "")


def test_execute_job_missing(pg_engine: Engine) -> None:
    execute_job(pg_engine, 999_999_999, cycle_fn=fast_fn)  # не должно падать


def test_execute_job_publishes_nudges(pg_engine: Engine) -> None:
    uid = _uid()
    store = JobStore(pg_engine, uid)
    job_id = store.create_job()
    bus = RecordingBus()
    execute_job(pg_engine, job_id, cycle_fn=fast_fn, bus=bus)
    # nudge после каждого события: started, search, done
    assert bus.published == [job_id, job_id, job_id]


def test_execute_job_bus_failure_does_not_break_job(pg_engine: Engine) -> None:
    uid = _uid()
    store = JobStore(pg_engine, uid)
    job_id = store.create_job()
    execute_job(pg_engine, job_id, cycle_fn=fast_fn, bus=BrokenBus())
    job = store.get_job(job_id)
    assert job is not None
    assert job["status"] == "done"


# ===================================================== JobRunner: celery-режим
def test_runner_celery_mode_dispatches(
    pg_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.app import tasks

    calls: list[int] = []

    class FakeTask:
        def delay(self, job_id: int) -> None:
            calls.append(job_id)

    monkeypatch.setattr(tasks, "run_job", FakeTask())
    uid = _uid()
    store = JobStore(pg_engine, uid)
    job_id = store.create_job()
    runner = JobRunner(pg_engine, cycle_fn=fast_fn, mode="celery")
    runner.submit(job_id)
    runner.shutdown(wait=True)  # no-op в celery-режиме
    assert calls == [job_id]
    # джоб не исполнен in-process — остаётся pending (выполнит воркер)
    assert store.get_job(job_id)["status"] == "pending"


def test_celery_task_eager(pg_engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    """run_job в eager mode: задача исполняется в процессе, без брокера."""
    from backend.app import tasks
    from backend.app.celery_app import celery_app

    monkeypatch.setattr(tasks, "default_cycle_fn", fast_fn)
    uid = _uid()
    store = JobStore(pg_engine, uid)
    job_id = store.create_job()
    celery_app.conf.task_always_eager = True
    try:
        tasks.run_job.delay(job_id)
    finally:
        celery_app.conf.task_always_eager = False
    job = wait_terminal(store, job_id)
    assert job["status"] == "done"
    assert job["result"] == {"ok": True, "resumes": 1}


# ================================================================== шина событий
def test_null_bus() -> None:
    bus = NullBus()
    bus.publish(1)  # no-op
    sub = bus.subscribe()

    async def scenario() -> None:
        await sub.start()
        assert await sub.wait(1, timeout=0.05) is False
        await sub.close()

    asyncio.run(scenario())


def _redis_or_skip() -> str:
    host = os.environ.get("REDIS_HOST", "localhost")
    port = os.environ.get("REDIS_PORT", "6379")
    url = f"redis://{host}:{port}/0"
    import redis

    client = redis.Redis.from_url(url, socket_connect_timeout=2)
    try:
        client.ping()
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"Redis недоступен: {e}")
    finally:
        client.close()
    return url


def test_redis_bus_roundtrip() -> None:
    """publish → nudge доставлен подписчику; чужой job_id — таймаут."""
    url = _redis_or_skip()
    bus = RedisEventBus(url)

    async def scenario() -> None:
        sub = bus.subscribe()
        await sub.start()
        try:
            bus.publish(4242)
            assert await sub.wait(4242, timeout=5.0) is True
            assert await sub.wait(999, timeout=0.3) is False
        finally:
            await sub.close()

    asyncio.run(scenario())


# ================================================================== SSE + шина
def test_api_sse_with_bus(pg_engine: Engine) -> None:
    """SSE с шиной (process-режим, фейковая шина): события как раньше,
    подписка открыта и закрыта."""
    bus = RecordingBus()
    runner = JobRunner(pg_engine, cycle_fn=fast_fn)
    app = create_app(runner=runner, events_bus=bus)
    with TestClient(app) as client:
        tokens, uid = _register(client)
        h = _auth(tokens)
        r = client.post("/jobs", json={}, headers=h)
        job_id = r.json()["id"]
        store = JobStore(pg_engine, uid)
        job = wait_terminal(store, job_id)
        assert job["status"] == "done"
        with client.stream("GET", f"/jobs/{job_id}/events", headers=h) as resp:
            assert resp.status_code == 200
            assert "text/event-stream" in resp.headers["content-type"]
            body = "".join(resp.iter_text())
        assert "event: created" in body
        assert "event: done" in body
        assert bus.subscribed == 1
        assert bus.closed == 1


def test_api_sse_with_bus_live(pg_engine: Engine) -> None:
    """SSE с шиной во время выполнения джоба: live-события до терминального."""
    release = threading.Event()
    bus = RecordingBus()
    runner = JobRunner(pg_engine, cycle_fn=make_blocking_fn(release))
    app = create_app(runner=runner, events_bus=bus)
    with TestClient(app) as client:
        tokens, uid = _register(client)
        h = _auth(tokens)
        r = client.post("/jobs", json={}, headers=h)
        job_id = r.json()["id"]
        store = JobStore(pg_engine, uid)
        with client.stream("GET", f"/jobs/{job_id}/events", headers=h) as resp:
            chunks: list[str] = []
            released = False
            for chunk in resp.iter_text():
                chunks.append(chunk)
                if not released and "event: started" in "".join(chunks):
                    release.set()
                    released = True
            body = "".join(chunks)
        assert "event: created" in body
        assert "event: started" in body
        assert "event: done" in body
        job = store.get_job(job_id)
        assert job is not None
        assert job["status"] == "done"
        assert bus.subscribed == 1
        assert bus.closed == 1


def test_create_app_default_bus() -> None:
    """Без инжекта: runner_mode=process (дефолт) → NullBus."""
    app = create_app()
    with TestClient(app) as client:
        assert isinstance(client.app.state.events_bus, NullBus)
        assert client.get("/healthz").status_code == 200
