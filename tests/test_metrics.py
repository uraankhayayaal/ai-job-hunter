"""Мониторинг (этап 9, секция 3): core.metrics.MetricsStore (test DB).

Требуют Postgres (POSTGRES_* из conftest); пропускаются, если БД недоступна.
Схема создаётся в фикстуре через create_all (system_events в core_metadata).
Таблица system_events чистится перед каждым тестом для изоляции (append-only
в проде, но в тестах нужна детерминированность счётчиков).
"""
from __future__ import annotations

import os

import pytest
from sqlalchemy import create_engine, select, text

from core.metrics import (
    EVENT_CAPTCHA,
    EVENT_JOB_DONE,
    EVENT_JOB_FAILED,
    EVENT_SOURCE_ERROR,
    MetricsStore,
    source_from_error,
)
from core.sql_schema import core_metadata, system_events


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
    core_metadata.create_all(eng)
    with eng.begin() as conn:
        conn.execute(text("DELETE FROM system_events"))
    yield eng
    eng.dispose()


# ------------------------------------------------------------------ source_from_error
def test_source_from_error_known():
    assert source_from_error("hh.ru: капча") == "hh"
    assert source_from_error("career.habr.com: timeout") == "habr"
    assert source_from_error("getmatch.ru: 500") == "getmatch"
    assert source_from_error("browser pool: evicted") == "browser"
    assert source_from_error("CDP: connection refused") == "browser"


def test_source_from_error_unknown():
    assert source_from_error("что-то неизвестное") is None
    assert source_from_error("") is None


# ------------------------------------------------------------------ запись
def test_record_returns_id(engine):
    store = MetricsStore(engine)
    eid = store.record(EVENT_JOB_DONE, source="hh", user_id=1, detail={"ok": True})
    assert eid > 0


def test_record_persists_fields(engine):
    store = MetricsStore(engine)
    eid = store.record(EVENT_CAPTCHA, source="hh", user_id=42, detail={"msg": "x"})
    with engine.connect() as conn:
        row = conn.execute(
            select(
                system_events.c.event_type,
                system_events.c.source,
                system_events.c.user_id,
                system_events.c.detail,
            ).where(system_events.c.id == eid)
        ).one()
    assert row[0] == EVENT_CAPTCHA
    assert row[1] == "hh"
    assert row[2] == 42
    assert row[3] == {"msg": "x"}


# ------------------------------------------------------------------ агрегация
def test_summary_counts(engine):
    store = MetricsStore(engine)
    store.record(EVENT_CAPTCHA, source="hh")
    store.record(EVENT_CAPTCHA, source="hh")
    store.record(EVENT_SOURCE_ERROR, source="habr")
    summary = store.summary(window_minutes=60)
    assert summary["window_minutes"] == 60
    assert summary["totals"].get(EVENT_CAPTCHA, 0) == 2
    assert summary["totals"].get(EVENT_SOURCE_ERROR, 0) == 1
    assert summary["by_source"].get("hh", {}).get(EVENT_CAPTCHA, 0) == 2
    assert summary["by_source"].get("habr", {}).get(EVENT_SOURCE_ERROR, 0) == 1
    assert "generated_at" in summary


def test_summary_null_source_grouped_as_unknown(engine):
    store = MetricsStore(engine)
    store.record(EVENT_JOB_FAILED)  # source=NULL
    summary = store.summary(window_minutes=60)
    assert summary["by_source"].get("unknown", {}).get(EVENT_JOB_FAILED, 0) == 1


def test_recent_returns_events(engine):
    store = MetricsStore(engine)
    eid = store.record(EVENT_JOB_DONE, source="hh", detail={"mark": "recent-test"})
    items = store.recent(limit=50)
    ids = [item["id"] for item in items]
    assert eid in ids
    for item in items:
        assert "event_type" in item
        assert "created_at" in item


def test_recent_respects_limit(engine):
    store = MetricsStore(engine)
    for _ in range(5):
        store.record(EVENT_JOB_DONE, source="hh")
    items = store.recent(limit=3)
    assert len(items) == 3


def test_count_in_window(engine):
    store = MetricsStore(engine)
    store.record(EVENT_CAPTCHA, source="hh")
    store.record(EVENT_CAPTCHA, source="hh")
    count = store.count_in_window(EVENT_CAPTCHA, "hh", window_minutes=60)
    assert count == 2


def test_count_in_window_source_none(engine):
    store = MetricsStore(engine)
    store.record(EVENT_JOB_FAILED)  # source=NULL
    store.record(EVENT_JOB_FAILED, source="hh")
    # NULL-сегмент считает только события без источника
    assert store.count_in_window(EVENT_JOB_FAILED, None, window_minutes=60) == 1
    assert store.count_in_window(EVENT_JOB_FAILED, "hh", window_minutes=60) == 1
