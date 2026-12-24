"""E2E-тест Этапа 3: регистрация → подключение hh.ru → запуск цикла → данные в API.

Полный поток через HTTP (TestClient = «curl»): /auth/register → /hh/connection →
/jobs → данные (vacancies/research/dashboard). Цикл выполняется fake cycle_fn,
который читает подключённые слоты (hash из POST /hh/connection) и пишет реальные
данные в SqlStorage без live hh.ru/CDP. В E2E-контексте проверяются изоляция двух
пользователей и SSE-прогресс цикла. Требуют Postgres; пропускаются, если БД
недоступна.
"""
from __future__ import annotations

import itertools
import os
import random
import time
import uuid
from collections.abc import Callable, Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from backend.app.config import get_settings
from backend.app.main import create_app
from backend.app.models import Base
from backend.app.ratelimit import reset_auth_limiter
from backend.app.runner import JobRunner
from core.jobs import TERMINAL_STATUSES, JobStore
from core.sql_schema import core_metadata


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


# fake cycle_fn: читает подключённые слоты (hash из POST /hh/connection) и пишет
# реальные данные в SqlStorage (вакансии + research) без live hh.ru/CDP.
def e2e_cycle_fn(user_id: int, params: dict, engine: Engine, on_step) -> dict:
    from core.storage.sql import SqlStorage
    from core.workspace import Workspace

    ws = Workspace(user_id=user_id, db_url=get_settings().database_url)
    storage = SqlStorage(ws, engine=engine)
    connected = {
        s.strip().upper()
        for s, rec in storage.load_resumes().items()
        if str(rec.get("resume_hash") or "").strip()
    }
    slots = sorted(connected) or ["R1"]
    vacancies_written = 0
    for slot in slots:
        on_step("search", slot, {"total": 2})
        storage.upsert_vacancy({
            "source": "hh", "id": "9001", "резюме": slot,
            "найдено": "2026-12-24", "исследовано": "2026-12-24",
            "компания": "Acme", "вакансия": "Senior Go Developer",
            "url": "https://hh.ru/vacancy/9001", "вилка": "250000-350000",
            "формат": "remote", "релевантность": "высокая", "fit_score": "9",
            "важное": "Go, Kubernetes", "треб_общие": "Go; SQL",
            "треб_ключевые": "Kubernetes", "треб_нишевые": "eBPF",
            "статус": "проанализирована", "топ10": "да", "отклик": "",
            "повтор_не_ранее": "", "примечания": "",
        })
        storage.upsert_vacancy({
            "source": "hh", "id": "9002", "резюме": slot,
            "найдено": "2026-12-24", "исследовано": "2026-12-24",
            "компания": "Globex", "вакансия": "Backend Python",
            "url": "https://hh.ru/vacancy/9002", "вилка": "",
            "формат": "hybrid", "релевантность": "средняя", "fit_score": "6",
            "важное": "Python", "треб_общие": "Python; FastAPI",
            "треб_ключевые": "FastAPI", "треб_нишевые": "",
            "статус": "проанализирована", "топ10": "", "отклик": "",
            "повтор_не_ранее": "", "примечания": "",
        })
        vacancies_written += 2
        on_step("research", slot, {"researched": 2})
        storage.append_research_event({
            "source": "hh", "дата": "2026-12-24", "id": "9001", "резюме": slot,
            "компания": "Acme", "вакансия": "Senior Go Developer",
            "треб_общие": "Go; SQL", "треб_ключевые": "Kubernetes", "треб_нишевые": "eBPF",
            "вилка": "250000-350000", "формат": "remote", "релевантность": "высокая",
            "топ10": "да",
        })
        storage.append_research_event({
            "source": "hh", "дата": "2026-12-24", "id": "9002", "резюме": slot,
            "компания": "Globex", "вакансия": "Backend Python",
            "треб_общие": "Python; FastAPI", "треб_ключевые": "FastAPI", "треб_нишевые": "",
            "вилка": "", "формат": "hybrid", "релевантность": "средняя", "топ10": "",
        })
        on_step("top10", slot, {"top10": 1})
    return {"ok": True, "resumes": len(slots), "vacancies": vacancies_written}


def _register(client: TestClient, password: str = "secret-pass-123") -> tuple[dict, int]:
    email = f"e2e_{uuid.uuid4().hex[:12]}@example.com"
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


def _connect_hh(client: TestClient, h: dict, hash_: str = "abc123") -> None:
    r = client.post("/hh/connection", headers=h, json={
        "resumes": {"R1": {"hash": hash_, "title": "Senior Go Dev", "role": "developer"}},
    })
    assert r.status_code == 200, r.text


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


# ============================================================ E2E полный поток
def test_e2e_full_flow(pg_engine: Engine) -> None:
    app, _ = _app_with(pg_engine, e2e_cycle_fn)
    with TestClient(app) as client:
        # 1. регистрация
        tokens, uid = _register(client)
        h = _auth(tokens)

        # 2. подключение hh.ru (сохранение hash резюме на слот)
        _connect_hh(client, h)
        conn = client.get("/hh/connection", headers=h).json()
        assert conn["connected"] is True
        assert conn["slots"]["R1"]["has_hash"] is True
        assert conn["slots"]["R1"]["title"] == "Senior Go Dev"

        # 3. запуск цикла
        r = client.post("/jobs", json={"resumes": ["R1"], "top": 10}, headers=h)
        assert r.status_code == 202, r.text
        job_id = r.json()["id"]
        store = JobStore(pg_engine, uid)
        job = wait_terminal(store, job_id)
        assert job["status"] == "done", job
        assert job["result"]["resumes"] == 1
        assert job["result"]["vacancies"] == 2

        # 4. данные видны в API
        r = client.get("/vacancies", headers=h)
        assert r.status_code == 200
        body = r.json()
        assert body["total"] == 2
        assert {i["id"] for i in body["items"]} == {"9001", "9002"}
        assert {i["company"] for i in body["items"]} == {"Acme", "Globex"}

        r = client.get("/research", headers=h)
        assert r.status_code == 200
        assert r.json()["total"] == 2

        r = client.get("/dashboard", headers=h)
        assert r.status_code == 200
        assert r.json()["vacancies"]["total"] == 2
        assert r.json()["vacancies"]["researched"] == 2
        assert r.json()["vacancies"]["top10"] == 1


def test_e2e_sse_progress(pg_engine: Engine) -> None:
    """SSE: прогресс цикла (search/research/top10/done) виден в реальном времени."""
    app, _ = _app_with(pg_engine, e2e_cycle_fn)
    with TestClient(app) as client:
        tokens, uid = _register(client)
        h = _auth(tokens)
        _connect_hh(client, h)
        r = client.post("/jobs", json={"resumes": ["R1"]}, headers=h)
        job_id = r.json()["id"]
        store = JobStore(pg_engine, uid)
        wait_terminal(store, job_id)
        with client.stream("GET", f"/jobs/{job_id}/events", headers=h) as resp:
            assert resp.status_code == 200
            assert "text/event-stream" in resp.headers["content-type"]
            body = "".join(resp.iter_text())
        for ev in ("created", "started", "search", "research", "top10", "done"):
            assert f"event: {ev}" in body, f"нет события {ev} в SSE-потоке"


def test_e2e_isolation_two_users(pg_engine: Engine) -> None:
    """Два тестовых пользователя: данные строго изолированы (E2E-контекст)."""
    app, _ = _app_with(pg_engine, e2e_cycle_fn)
    with TestClient(app) as client:
        tokens_a, uid_a = _register(client)
        tokens_b, uid_b = _register(client)
        h_a, h_b = _auth(tokens_a), _auth(tokens_b)

        # оба подключают hh.ru и запускают цикл
        for h, uid in ((h_a, uid_a), (h_b, uid_b)):
            _connect_hh(client, h)
            r = client.post("/jobs", json={"resumes": ["R1"]}, headers=h)
            assert r.status_code == 202, r.text
            job_id = r.json()["id"]
            wait_terminal(JobStore(pg_engine, uid), job_id)

        # каждый видит только свои 2 вакансии (а не 4)
        va = client.get("/vacancies", headers=h_a).json()
        vb = client.get("/vacancies", headers=h_b).json()
        assert va["total"] == 2
        assert vb["total"] == 2

        # джобы изолированы: A не видит джоб B даже по id
        jobs_a = client.get("/jobs", headers=h_a).json()
        jobs_b = client.get("/jobs", headers=h_b).json()
        assert jobs_a["total"] == 1
        assert jobs_b["total"] == 1
        job_id_a = jobs_a["items"][0]["id"]
        assert client.get(f"/jobs/{job_id_a}", headers=h_b).status_code == 404
        assert client.get(f"/jobs/{job_id_a}/events", headers=h_b).status_code == 404
