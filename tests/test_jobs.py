"""Тесты Task 3: JobStore (state machine), JobRunner (in-process), REST /jobs.

JobStore/JobRunner — unit/integration на Postgres (jobs/job_events). API-тесты —
через create_app(runner=JobRunner(engine, cycle_fn=mock)) + TestClient.
Требуют Postgres; пропускаются, если БД недоступна.
"""
from __future__ import annotations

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

from backend.app.main import create_app
from backend.app.models import Base
from backend.app.ratelimit import reset_auth_limiter
from backend.app.runner import JobRunner
from core.jobs import TERMINAL_STATUSES, JobError, JobStore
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


def _app_with(engine: Engine, cycle_fn: Callable):
    runner = JobRunner(engine, cycle_fn=cycle_fn)
    return create_app(runner=runner), runner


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


# ============================================================ JobStore (unit)
def test_create_and_get(pg_engine: Engine) -> None:
    uid = _uid()
    store = JobStore(pg_engine, uid)
    job_id = store.create_job(type="cycle", params={"resumes": ["R1"]})
    job = store.get_job(job_id)
    assert job is not None
    assert job["user_id"] == uid
    assert job["type"] == "cycle"
    assert job["status"] == "pending"
    assert job["attempt"] == 1
    assert job["max_attempts"] == 3
    assert job["params"] == {"resumes": ["R1"]}
    assert job["error"] is None
    assert job["result"] is None


def test_transition_valid_chain(pg_engine: Engine) -> None:
    uid = _uid()
    store = JobStore(pg_engine, uid)
    job_id = store.create_job()
    running = store.transition(job_id, "running")
    assert running["status"] == "running"
    assert running["started_at"] is not None
    done = store.transition(job_id, "done", result={"ok": True})
    assert done["status"] == "done"
    assert done["finished_at"] is not None
    assert done["result"] == {"ok": True}


def test_transition_invalid(pg_engine: Engine) -> None:
    uid = _uid()
    store = JobStore(pg_engine, uid)
    job_id = store.create_job()
    with pytest.raises(JobError):
        store.transition(job_id, "done")  # pending -> done запрещено
    store.transition(job_id, "running")
    with pytest.raises(JobError):
        store.transition(job_id, "pending")  # running -> pending запрещено


def test_transition_not_found(pg_engine: Engine) -> None:
    uid = _uid()
    store = JobStore(pg_engine, uid)
    with pytest.raises(JobError):
        store.transition(999_999_999, "running")


def test_unknown_status(pg_engine: Engine) -> None:
    uid = _uid()
    store = JobStore(pg_engine, uid)
    job_id = store.create_job()
    with pytest.raises(JobError):
        store.transition(job_id, "bogus")


def test_isolation_between_users(pg_engine: Engine) -> None:
    uid_a, uid_b = _uid(), _uid()
    store_a = JobStore(pg_engine, uid_a)
    store_b = JobStore(pg_engine, uid_b)
    job_id = store_a.create_job()
    assert store_a.get_job(job_id) is not None
    assert store_b.get_job(job_id) is None
    assert store_b.list_jobs() == []
    assert store_b.has_active_job() is False
    assert store_a.has_active_job() is True


def test_has_active_job_terminal(pg_engine: Engine) -> None:
    uid = _uid()
    store = JobStore(pg_engine, uid)
    job_id = store.create_job()
    assert store.has_active_job() is True
    store.transition(job_id, "running")
    assert store.has_active_job() is True
    store.finish(job_id, "done")
    assert store.has_active_job() is False
    assert store.active_job() is None


def test_events_and_after_id(pg_engine: Engine) -> None:
    uid = _uid()
    store = JobStore(pg_engine, uid)
    job_id = store.create_job()
    e1 = store.emit_event(job_id, "created")
    e2 = store.emit_event(job_id, "started")
    e3 = store.emit_event(job_id, "search", {"resume": "R1"})
    assert e1 < e2 < e3
    all_events = store.get_events(job_id)
    assert [e["event_type"] for e in all_events] == ["created", "started", "search"]
    after = store.get_events(job_id, after_id=e2)
    assert [e["event_type"] for e in after] == ["search"]
    assert after[0]["data"] == {"resume": "R1"}
    assert store.get_events(job_id, after_id=e3) == []


def test_retry_from_failed(pg_engine: Engine) -> None:
    uid = _uid()
    store = JobStore(pg_engine, uid)
    job_id = store.create_job()
    store.transition(job_id, "running")
    store.finish(job_id, "failed", error="сбой")
    retried = store.retry(job_id)
    assert retried["status"] == "pending"
    assert retried["attempt"] == 2
    assert retried["error"] is None
    assert retried["started_at"] is None
    assert retried["finished_at"] is None
    events = store.get_events(job_id)
    assert events[-1]["event_type"] == "retry"
    assert events[-1]["data"] == {"attempt": 2}


def test_retry_from_needs_captcha(pg_engine: Engine) -> None:
    uid = _uid()
    store = JobStore(pg_engine, uid)
    job_id = store.create_job()
    store.transition(job_id, "running")
    store.finish(job_id, "needs_captcha", error="капча")
    retried = store.retry(job_id)
    assert retried["status"] == "pending"
    assert retried["attempt"] == 2


def test_retry_invalid_status(pg_engine: Engine) -> None:
    uid = _uid()
    store = JobStore(pg_engine, uid)
    job_id = store.create_job()
    with pytest.raises(JobError):
        store.retry(job_id)  # pending нельзя повторить
    store.transition(job_id, "running")
    store.finish(job_id, "done")
    with pytest.raises(JobError):
        store.retry(job_id)  # done нельзя повторить


def test_retry_limit_exhausted(pg_engine: Engine) -> None:
    uid = _uid()
    store = JobStore(pg_engine, uid)
    job_id = store.create_job()
    store.transition(job_id, "running")
    store.finish(job_id, "failed", error="e1")
    store.retry(job_id)  # attempt 2
    store.transition(job_id, "running")
    store.finish(job_id, "failed", error="e2")
    store.retry(job_id)  # attempt 3
    store.transition(job_id, "running")
    store.finish(job_id, "failed", error="e3")
    job = store.get_job(job_id)
    assert job["attempt"] == 3
    assert job["max_attempts"] == 3
    with pytest.raises(JobError):
        store.retry(job_id)  # лимит исчерпан


def test_finish_done_with_result(pg_engine: Engine) -> None:
    uid = _uid()
    store = JobStore(pg_engine, uid)
    job_id = store.create_job()
    store.transition(job_id, "running")
    finished = store.finish(job_id, "done", result={"resumes": 2})
    assert finished["status"] == "done"
    assert finished["result"] == {"resumes": 2}
    events = store.get_events(job_id)
    assert events[-1]["event_type"] == "done"
    assert events[-1]["data"]["result"] == {"resumes": 2}


def test_finish_failed_with_event_data(pg_engine: Engine) -> None:
    uid = _uid()
    store = JobStore(pg_engine, uid)
    job_id = store.create_job()
    store.transition(job_id, "running")
    finished = store.finish(
        job_id, "failed", error="сбой", event_data={"attempt": 1, "final": False}
    )
    assert finished["status"] == "failed"
    assert finished["error"] == "сбой"
    events = store.get_events(job_id)
    assert events[-1]["event_type"] == "failed"
    assert events[-1]["data"]["error"] == "сбой"
    assert events[-1]["data"]["attempt"] == 1
    assert events[-1]["data"]["final"] is False


def test_finish_invalid_transition(pg_engine: Engine) -> None:
    uid = _uid()
    store = JobStore(pg_engine, uid)
    job_id = store.create_job()
    with pytest.raises(JobError):
        store.finish(job_id, "done")  # pending -> done запрещено


def test_finish_non_terminal(pg_engine: Engine) -> None:
    uid = _uid()
    store = JobStore(pg_engine, uid)
    job_id = store.create_job()
    store.transition(job_id, "running")
    with pytest.raises(JobError):
        store.finish(job_id, "running")  # не терминальный


def test_list_jobs_order(pg_engine: Engine) -> None:
    uid = _uid()
    store = JobStore(pg_engine, uid)
    ids = [store.create_job() for _ in range(3)]
    items = store.list_jobs()
    assert [j["id"] for j in items] == sorted(ids, reverse=True)
    limited = store.list_jobs(limit=2)
    assert len(limited) == 2


# ========================================================= JobRunner (интегр.)
def test_runner_success(pg_engine: Engine) -> None:
    uid = _uid()
    store = JobStore(pg_engine, uid)
    job_id = store.create_job()
    runner = JobRunner(pg_engine, cycle_fn=fast_fn)
    runner.submit(job_id)
    try:
        job = wait_terminal(store, job_id)
    finally:
        runner.shutdown(wait=True)
    assert job["status"] == "done"
    assert job["result"] == {"ok": True, "resumes": 1}
    assert job["current_step"] == "R1:search"
    types = [e["event_type"] for e in store.get_events(job_id)]
    assert "started" in types
    assert "search" in types
    assert "done" in types


def test_runner_captcha(pg_engine: Engine) -> None:
    uid = _uid()
    store = JobStore(pg_engine, uid)
    job_id = store.create_job()
    runner = JobRunner(pg_engine, cycle_fn=captcha_fn)
    runner.submit(job_id)
    try:
        job = wait_terminal(store, job_id)
    finally:
        runner.shutdown(wait=True)
    assert job["status"] == "needs_captcha"
    assert "капча" in (job["error"] or "")
    types = [e["event_type"] for e in store.get_events(job_id)]
    assert "needs_captcha" in types


def test_runner_source_error(pg_engine: Engine) -> None:
    uid = _uid()
    store = JobStore(pg_engine, uid)
    job_id = store.create_job()
    runner = JobRunner(pg_engine, cycle_fn=source_err_fn)
    runner.submit(job_id)
    try:
        job = wait_terminal(store, job_id)
    finally:
        runner.shutdown(wait=True)
    assert job["status"] == "failed"
    assert "сбой" in (job["error"] or "")
    events = store.get_events(job_id)
    failed_ev = next(e for e in events if e["event_type"] == "failed")
    assert failed_ev["data"]["attempt"] == 1
    assert failed_ev["data"]["final"] is False


def test_runner_unexpected_error(pg_engine: Engine) -> None:
    uid = _uid()
    store = JobStore(pg_engine, uid)
    job_id = store.create_job()
    runner = JobRunner(pg_engine, cycle_fn=boom_fn)
    runner.submit(job_id)
    try:
        job = wait_terminal(store, job_id)
    finally:
        runner.shutdown(wait=True)
    assert job["status"] == "failed"
    assert "непредвиденная" in (job["error"] or "")


def test_runner_retry_flow(pg_engine: Engine) -> None:
    uid = _uid()
    store = JobStore(pg_engine, uid)
    job_id = store.create_job()
    # первый прогон — сбой
    runner = JobRunner(pg_engine, cycle_fn=source_err_fn)
    runner.submit(job_id)
    try:
        job = wait_terminal(store, job_id)
    finally:
        runner.shutdown(wait=True)
    assert job["status"] == "failed"
    # retry -> pending (attempt 2)
    store.retry(job_id)
    # второй прогон — успех
    runner2 = JobRunner(pg_engine, cycle_fn=fast_fn)
    runner2.submit(job_id)
    try:
        job = wait_terminal(store, job_id)
    finally:
        runner2.shutdown(wait=True)
    assert job["status"] == "done"
    assert job["attempt"] == 2


def test_runner_ignores_missing_job(pg_engine: Engine) -> None:
    runner = JobRunner(pg_engine, cycle_fn=fast_fn)
    runner.submit(999_999_999)  # не существует — не должно падать
    runner.shutdown(wait=True)


# ================================================================= API /jobs
def test_api_start_and_get_job(pg_engine: Engine) -> None:
    app, _ = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        tokens, uid = _register(client)
        h = _auth(tokens)
        r = client.post("/jobs", json={"resumes": ["R1"], "top": 5}, headers=h)
        assert r.status_code == 202, r.text
        body = r.json()
        assert body["status"] == "pending"
        assert body["type"] == "cycle"
        assert body["params"] == {"resumes": ["R1"], "top": 5}
        job_id = body["id"]
        store = JobStore(pg_engine, uid)
        job = wait_terminal(store, job_id)
        assert job["status"] == "done"
        g = client.get(f"/jobs/{job_id}", headers=h)
        assert g.status_code == 200
        assert g.json()["status"] == "done"
        assert g.json()["result"] == {"ok": True, "resumes": 1}


def test_api_start_validation(pg_engine: Engine) -> None:
    app, _ = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        tokens, _ = _register(client)
        h = _auth(tokens)
        assert client.post("/jobs", json={"top": 0}, headers=h).status_code == 422
        assert client.post("/jobs", json={"top": 100}, headers=h).status_code == 422
        assert client.post("/jobs", json={"type": "unknown"}, headers=h).status_code == 422


def test_api_one_active_job_conflict(pg_engine: Engine) -> None:
    release = threading.Event()
    app, _ = _app_with(pg_engine, make_blocking_fn(release))
    with TestClient(app) as client:
        tokens, uid = _register(client)
        h = _auth(tokens)
        r1 = client.post("/jobs", json={}, headers=h)
        assert r1.status_code == 202, r1.text
        job_id = r1.json()["id"]
        r2 = client.post("/jobs", json={}, headers=h)
        assert r2.status_code == 409
        release.set()
        store = JobStore(pg_engine, uid)
        job = wait_terminal(store, job_id)
        assert job["status"] == "done"


def test_api_list_jobs(pg_engine: Engine) -> None:
    app, _ = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        tokens, uid = _register(client)
        h = _auth(tokens)
        store = JobStore(pg_engine, uid)
        ids = []
        for _ in range(2):
            r = client.post("/jobs", json={}, headers=h)
            assert r.status_code == 202
            jid = r.json()["id"]
            ids.append(jid)
            wait_terminal(store, jid)
        listing = client.get("/jobs", headers=h).json()
        assert listing["total"] == 2
        assert {item["id"] for item in listing["items"]} == set(ids)


def test_api_sse_events(pg_engine: Engine) -> None:
    app, _ = _app_with(pg_engine, fast_fn)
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
        assert "event: started" in body
        assert "event: done" in body


def test_api_sse_last_event_id(pg_engine: Engine) -> None:
    app, _ = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        tokens, uid = _register(client)
        h = _auth(tokens)
        r = client.post("/jobs", json={}, headers=h)
        job_id = r.json()["id"]
        store = JobStore(pg_engine, uid)
        wait_terminal(store, job_id)
        events = store.get_events(job_id)
        started = next(e for e in events if e["event_type"] == "started")
        with client.stream(
            "GET",
            f"/jobs/{job_id}/events",
            headers={**h, "Last-Event-ID": str(started["id"])},
        ) as resp:
            body = "".join(resp.iter_text())
        assert "event: started" not in body
        assert "event: created" not in body
        assert "event: done" in body


def test_api_retry_endpoint(pg_engine: Engine) -> None:
    state = {"calls": 0}

    def flaky_fn(user_id, params, engine, on_step):
        state["calls"] += 1
        if state["calls"] == 1:
            raise SourceError("сбой первой попытки")
        on_step("search", "R1", {})
        return {"ok": True}

    app, _ = _app_with(pg_engine, flaky_fn)
    with TestClient(app) as client:
        tokens, uid = _register(client)
        h = _auth(tokens)
        r = client.post("/jobs", json={}, headers=h)
        job_id = r.json()["id"]
        store = JobStore(pg_engine, uid)
        job = wait_terminal(store, job_id)
        assert job["status"] == "failed"
        assert job["attempt"] == 1
        r2 = client.post(f"/jobs/{job_id}/retry", headers=h)
        assert r2.status_code == 200, r2.text
        assert r2.json()["status"] == "pending"
        assert r2.json()["attempt"] == 2
        job = wait_terminal(store, job_id)
        assert job["status"] == "done"
        assert job["attempt"] == 2


def test_api_retry_wrong_status(pg_engine: Engine) -> None:
    app, _ = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        tokens, uid = _register(client)
        h = _auth(tokens)
        r = client.post("/jobs", json={}, headers=h)
        job_id = r.json()["id"]
        store = JobStore(pg_engine, uid)
        wait_terminal(store, job_id)  # done
        r2 = client.post(f"/jobs/{job_id}/retry", headers=h)
        assert r2.status_code == 409


def test_api_isolation(pg_engine: Engine) -> None:
    app, _ = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        tokens_a, uid_a = _register(client)
        tokens_b, _ = _register(client)
        h_a, h_b = _auth(tokens_a), _auth(tokens_b)
        r = client.post("/jobs", json={}, headers=h_a)
        job_id = r.json()["id"]
        assert client.get(f"/jobs/{job_id}", headers=h_b).status_code == 404
        assert client.get("/jobs", headers=h_b).json()["total"] == 0
        assert client.get(f"/jobs/{job_id}", headers=h_a).status_code == 200
        # SSE чужого джоба — 404
        assert (
            client.get(f"/jobs/{job_id}/events", headers=h_b).status_code == 404
        )


def test_api_not_found(pg_engine: Engine) -> None:
    app, _ = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        tokens, _ = _register(client)
        h = _auth(tokens)
        assert client.get("/jobs/99999999", headers=h).status_code == 404
