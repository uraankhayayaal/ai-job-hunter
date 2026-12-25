"""REST API: публичный мониторинг (этап 9, секция 3).

GET /monitoring/status, /monitoring/metrics, /monitoring/events — без
авторизации. Требуют Postgres (POSTGRES_* из conftest); пропускаются, если
БД недоступна. system_events чистится перед каждым тестом для изоляции.
"""
from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from backend.app.main import app
from backend.app.models import Base
from backend.app.routers.monitoring import read_memory_info
from core.metrics import EVENT_CAPTCHA, EVENT_JOB_DONE, MetricsStore
from core.sql_schema import core_metadata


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
    with eng.begin() as conn:
        conn.execute(text("DELETE FROM system_events"))
    yield eng
    eng.dispose()


@pytest.fixture
def client(engine):
    with TestClient(app) as c:
        yield c


# ------------------------------------------------------------------ /status
def test_status_shape(client):
    r = client.get("/monitoring/status")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] in ("ok", "degraded")
    assert isinstance(body["database"], bool)
    browser = body["browser"]
    assert "cdp_url" in browser
    assert "reachable" in browser
    assert "pool_enabled" in browser
    assert isinstance(body["alerts_enabled"], bool)
    assert body["uptime_s"] >= 0
    assert "checked_at" in body


def test_status_database_ok(client):
    # БД доступна (фикстура engine подключилась) → database=True
    r = client.get("/monitoring/status")
    assert r.status_code == 200
    assert r.json()["database"] is True


def test_status_reflects_settings(client):
    # endpoint отражает актуальные настройки (alerts_enabled)
    from backend.app.config import get_settings

    r = client.get("/monitoring/status")
    assert r.status_code == 200
    assert r.json()["alerts_enabled"] is get_settings().alerts_enabled


def test_status_memory_block(client):
    # блок memory (этап 4/9): total/available/used_percent
    r = client.get("/monitoring/status")
    assert r.status_code == 200
    mem = r.json()["memory"]
    assert "total_kb" in mem
    assert "available_kb" in mem
    assert "used_percent" in mem
    assert 0.0 <= mem["used_percent"] <= 100.0


# ------------------------------------------------------------------ read_memory_info
def test_read_memory_info_with_memavailable(tmp_path):
    p = tmp_path / "meminfo"
    p.write_text(
        "MemTotal:       8000000 kB\n"
        "MemFree:         1000000 kB\n"
        "MemAvailable:    3000000 kB\n"
        "Buffers:          500000 kB\n",
        encoding="utf-8",
    )
    mem = read_memory_info(str(p))
    assert mem["total_kb"] == 8_000_000.0
    # MemAvailable приоритетнее фолбэка
    assert mem["available_kb"] == 3_000_000.0
    assert mem["used_percent"] == round((8_000_000 - 3_000_000) / 8_000_000 * 100, 1)


def test_read_memory_info_fallback_without_memavailable(tmp_path):
    p = tmp_path / "meminfo"
    p.write_text(
        "MemTotal:       8000000 kB\n"
        "MemFree:         1000000 kB\n"
        "Buffers:          500000 kB\n"
        "Cached:           700000 kB\n",
        encoding="utf-8",
    )
    mem = read_memory_info(str(p))
    # фолбэк: MemFree+Buffers+Cached
    assert mem["available_kb"] == 2_200_000.0


def test_read_memory_info_missing_file(tmp_path):
    mem = read_memory_info(str(tmp_path / "nope"))
    assert mem == {"total_kb": 0.0, "available_kb": 0.0, "used_percent": 0.0}


# ------------------------------------------------------------------ /metrics
def test_metrics_shape(client):
    r = client.get("/monitoring/metrics")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["window_minutes"] == 60
    assert "totals" in body
    assert "by_source" in body
    assert "generated_at" in body


def test_metrics_custom_window(client):
    r = client.get("/monitoring/metrics?window_minutes=15")
    assert r.status_code == 200
    assert r.json()["window_minutes"] == 15


def test_metrics_window_bounds(client):
    assert client.get("/monitoring/metrics?window_minutes=0").status_code == 422
    assert client.get("/monitoring/metrics?window_minutes=2000").status_code == 422


def test_metrics_reflects_recorded_events(client, engine):
    store = MetricsStore(engine)
    store.record(EVENT_CAPTCHA, source="hh")
    r = client.get("/monitoring/metrics?window_minutes=60")
    assert r.status_code == 200
    body = r.json()
    assert body["totals"].get(EVENT_CAPTCHA, 0) == 1
    assert body["by_source"].get("hh", {}).get(EVENT_CAPTCHA, 0) == 1


# ------------------------------------------------------------------ /events
def test_events_shape(client):
    r = client.get("/monitoring/events")
    assert r.status_code == 200, r.text
    body = r.json()
    assert "items" in body
    assert "total" in body
    assert isinstance(body["items"], list)


def test_events_limit_bounds(client):
    assert client.get("/monitoring/events?limit=0").status_code == 422
    assert client.get("/monitoring/events?limit=501").status_code == 422


def test_events_returns_recorded(client, engine):
    store = MetricsStore(engine)
    eid = store.record(EVENT_JOB_DONE, source="hh", detail={"mark": "api-test"})
    r = client.get("/monitoring/events?limit=50")
    assert r.status_code == 200
    items = r.json()["items"]
    ids = [item["id"] for item in items]
    assert eid in ids


def test_events_empty_after_cleanup(client):
    # таблица очищена в фикстуре → событий нет
    r = client.get("/monitoring/events?limit=50")
    assert r.status_code == 200
    assert r.json()["items"] == []
