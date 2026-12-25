"""Privacy-аналитика: core store + API /analytics/event (httpx TestClient + test DB).

Требуют Postgres (POSTGRES_* из conftest); пропускаются, если БД недоступна.
Схема создаётся в фикстуре через create_all (analytics_events в core_metadata).
"""
from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text

from backend.app.main import app
from backend.app.models import Base
from backend.app.ratelimit import reset_analytics_limiter
from core.analytics import AnalyticsStore
from core.sql_schema import analytics_events, core_metadata


def _pg_url() -> str | None:
    host = os.environ.get("POSTGRES_HOST", "localhost")
    port = os.environ.get("POSTGRES_PORT", "5432")
    user = os.environ.get("POSTGRES_USER", "jobhunter")
    pwd = os.environ.get("POSTGRES_PASSWORD", "jobhunter")
    db = os.environ.get("POSTGRES_DB", "jobhunter_test")
    return f"postgresql+psycopg://{user}:{pwd}@{host}:{port}/{db}"


@pytest.fixture
def engine():
    url = _pg_url()
    if not url:
        pytest.skip("нет POSTGRES_* в окружении")
    eng = create_engine(url, future=True)
    try:
        with eng.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as e:  # noqa: BLE001 - любой сбой соединения -> skip
        eng.dispose()
        pytest.skip(f"Postgres недоступен: {e}")
    Base.metadata.create_all(eng)
    core_metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture
def client(engine):
    reset_analytics_limiter()
    with TestClient(app) as c:
        yield c


# ------------------------------------------------------------------ core store
def test_store_record_and_counts(engine):
    store = AnalyticsStore(engine)
    eid = store.record("page_view", "/")
    assert eid > 0
    store.record("cta_click", "/#pricing")
    counts = store.counts(days=1)
    assert counts.get("page_view", 0) >= 1
    assert counts.get("cta_click", 0) >= 1


def test_store_rejects_unknown_event_type(engine):
    from core.analytics import AnalyticsError

    store = AnalyticsStore(engine)
    with pytest.raises(AnalyticsError):
        store.record("not_a_real_event", "/")


def test_store_truncates_long_path(engine):
    store = AnalyticsStore(engine)
    eid = store.record("page_view", "/" + "a" * 900)
    assert eid > 0
    with engine.connect() as conn:
        row = conn.execute(
            select(analytics_events.c.path).where(analytics_events.c.id == eid)
        ).one()
    assert len(row[0]) <= 512


# ------------------------------------------------------------------ API
def test_event_valid(client):
    r = client.post("/analytics/event", json={"event_type": "page_view", "path": "/"})
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["ok"] is True
    assert body["id"] > 0


def test_event_default_path(client):
    r = client.post("/analytics/event", json={"event_type": "cta_click"})
    assert r.status_code == 202, r.text
    assert r.json()["ok"] is True


def test_event_invalid_type(client):
    r = client.post("/analytics/event", json={"event_type": "bogus", "path": "/"})
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "validation"


def test_event_missing_type(client):
    r = client.post("/analytics/event", json={"path": "/"})
    assert r.status_code == 422


def test_event_persisted(client, engine):
    r = client.post("/analytics/event", json={"event_type": "onboarding_complete", "path": "/onboarding"})
    assert r.status_code == 202
    eid = r.json()["id"]
    with engine.connect() as conn:
        row = conn.execute(
            select(analytics_events.c.event_type, analytics_events.c.path).where(
                analytics_events.c.id == eid
            )
        ).one()
    assert row[0] == "onboarding_complete"
    assert row[1] == "/onboarding"


def test_event_rate_limit(client):
    # лимит 30/мин на IP: 30 запросов ок, 31-й -> 429
    for _ in range(30):
        assert client.post("/analytics/event", json={"event_type": "page_view"}).status_code == 202
    r = client.post("/analytics/event", json={"event_type": "page_view"})
    assert r.status_code == 429
    assert r.json()["error"]["code"] == "rate_limited"
