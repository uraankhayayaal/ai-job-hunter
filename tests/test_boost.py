"""Тесты Task 2 (Boost endpoint + кулдаун ручных поднятий).

Unit: perform_boost (кулдаун -> source.boost -> запись) — boosted, cooldown
(активен/истёк), not_found, bad_slot, captcha (dict/exception), source_error,
unsupported, failed. Источник — FakeBoostSource (без CDP).
API: POST /resumes/{slot}/boost — auth, boosted, cooldown (409), captcha (424),
unsupported (409), not_found (404).
Требуют Postgres; пропускаются, если БД недоступна.
"""
from __future__ import annotations

import itertools
import os
import random
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from backend.app.boost_service import perform_boost
from backend.app.main import create_app
from backend.app.models import Base
from backend.app.ratelimit import reset_auth_limiter
from backend.app.runner import JobRunner
from core.sources.base import CaptchaError, SourceError, SourceNotSupported
from core.sql_schema import core_metadata
from core.storage.sql import SqlStorage


# ------------------------------------------------------------------ helpers
def _pg_url() -> str | None:
    host = os.environ.get("POSTGRES_HOST", "localhost")
    port = os.environ.get("POSTGRES_PORT", "5432")
    user = os.environ.get("POSTGRES_USER", "jobhunter")
    pwd = os.environ.get("POSTGRES_PASSWORD", "jobhunter")
    db = os.environ.get("POSTGRES_DB", "jobhunter_test")
    return f"postgresql+psycopg://{user}:{pwd}@{host}:{port}/{db}"


_UID = itertools.count(random.randint(1_000_000, 9_999_999))


def _uid() -> int:
    return next(_UID)


class _WS:
    """Минимальный stub Workspace: SqlStorage использует только ws.user_id."""

    def __init__(self, user_id: int) -> None:
        self.user_id = user_id


def _storage(engine: Engine, uid: int) -> SqlStorage:
    return SqlStorage(_WS(uid), engine=engine)


def fast_fn(user_id: int, params: dict, engine: Engine, on_step) -> dict:
    on_step("search", "R1", {"total": 1})
    return {"ok": True}


def _app_with(engine: Engine, cycle_fn: Callable):
    runner = JobRunner(engine, cycle_fn=cycle_fn)
    return create_app(runner=runner)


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


def _cfg() -> dict:
    return {"resume": {"manual_boost_cooldown_hours": 7}}


class FakeBoostSource:
    """Фейковый источник: boost возвращает заданный dict или бросает исключение."""

    def __init__(self, result: dict | None = None, exc: Exception | None = None) -> None:
        self._result = result if result is not None else {"R1": {"ok": True, "evidence": "ok"}}
        self._exc = exc
        self.calls: list[list[str]] = []

    def boost(self, resume_slots: list[str]) -> dict:
        self.calls.append(list(resume_slots))
        if self._exc is not None:
            raise self._exc
        return self._result


def _patch_boost(monkeypatch: pytest.MonkeyPatch, source: FakeBoostSource) -> None:
    monkeypatch.setattr(
        "backend.app.routers.resumes.build_source",
        lambda storage, settings, config=None: source,
    )
    monkeypatch.setattr(
        "backend.app.routers.resumes.load_process_config",
        lambda: _cfg(),
    )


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


# ============================================================ perform_boost
def test_perform_boost_boosted(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    st.upsert_resume("R1", role="developer")
    src = FakeBoostSource()
    now = datetime.now(UTC)
    r = perform_boost(st, src, _cfg(), "R1", now=now)
    assert r["status"] == "boosted"
    assert r["boosted_at"] == now.isoformat()
    assert r["evidence"] == "ok"
    assert src.calls == [["R1"]]
    # записано last_boosted_at
    assert st.load_resumes()["R1"]["last_boosted_at"] is not None


def test_perform_boost_cooldown_active(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    now = datetime.now(UTC)
    st.upsert_resume("R1", role="developer", last_boosted_at=now - timedelta(hours=1))
    src = FakeBoostSource()
    r = perform_boost(st, src, _cfg(), "R1", now=now)
    assert r["status"] == "cooldown"
    assert "кулдаун" in r["error"]
    assert r["retry_after"] is not None
    assert src.calls == []  # boost не вызывался


def test_perform_boost_cooldown_expired(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    now = datetime.now(UTC)
    st.upsert_resume("R1", role="developer", last_boosted_at=now - timedelta(hours=8))
    src = FakeBoostSource()
    r = perform_boost(st, src, _cfg(), "R1", now=now)
    assert r["status"] == "boosted"
    assert src.calls == [["R1"]]


def test_perform_boost_not_found(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    src = FakeBoostSource()
    r = perform_boost(st, src, _cfg(), "R1")
    assert r["status"] == "not_found"
    assert src.calls == []


def test_perform_boost_bad_slot(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    src = FakeBoostSource()
    r = perform_boost(st, src, _cfg(), "R3")
    assert r["status"] == "error"
    assert "R1 or R2" in r["error"]
    assert src.calls == []


def test_perform_boost_captcha_dict(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    st.upsert_resume("R1", role="developer")
    src = FakeBoostSource(result={"R1": {"ok": False, "captcha": True}})
    r = perform_boost(st, src, _cfg(), "R1")
    assert r["status"] == "needs_captcha"


def test_perform_boost_captcha_exc(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    st.upsert_resume("R1", role="developer")
    src = FakeBoostSource(exc=CaptchaError("капча"))
    r = perform_boost(st, src, _cfg(), "R1")
    assert r["status"] == "needs_captcha"


def test_perform_boost_source_error(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    st.upsert_resume("R1", role="developer")
    src = FakeBoostSource(exc=SourceError("cdp down"))
    r = perform_boost(st, src, _cfg(), "R1")
    assert r["status"] == "error"
    assert "cdp down" in r["error"]


def test_perform_boost_unsupported(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    st.upsert_resume("R1", role="developer")
    src = FakeBoostSource(exc=SourceNotSupported("boost не поддерживается"))
    r = perform_boost(st, src, _cfg(), "R1")
    assert r["status"] == "unsupported"
    assert "не поддерживается" in r["error"]


def test_perform_boost_failed(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    st.upsert_resume("R1", role="developer")
    src = FakeBoostSource(
        result={"R1": {"ok": False, "error": "кнопка не найдена", "cooldown": "до 15:00"}}
    )
    r = perform_boost(st, src, _cfg(), "R1")
    assert r["status"] == "error"
    assert "кнопка не найдена" in r["error"]
    assert r["cooldown"] == "до 15:00"
    # last_boosted_at не записан
    assert st.load_resumes()["R1"]["last_boosted_at"] is None


# ================================================================ API boost
def test_api_boost_requires_auth(pg_engine: Engine) -> None:
    app = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        assert client.post("/resumes/R1/boost").status_code == 401


def test_api_boost_boosted(pg_engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_boost(monkeypatch, FakeBoostSource())
    app = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        tokens, uid = _register(client)
        h = _auth(tokens)
        _storage(pg_engine, uid).upsert_resume("R1", role="developer")
        r = client.post("/resumes/R1/boost", headers=h)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["status"] == "boosted"
        assert body["slot"] == "R1"
        assert body["boosted_at"] is not None


def test_api_boost_cooldown(pg_engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_boost(monkeypatch, FakeBoostSource())
    app = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        tokens, uid = _register(client)
        h = _auth(tokens)
        _storage(pg_engine, uid).upsert_resume(
            "R1", role="developer",
            last_boosted_at=datetime.now(UTC) - timedelta(hours=1),
        )
        r = client.post("/resumes/R1/boost", headers=h)
        assert r.status_code == 409
        body = r.json()
        assert body["error"]["code"] == "cooldown"
        assert body["error"]["details"]["retry_after"] is not None


def test_api_boost_captcha(pg_engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_boost(monkeypatch, FakeBoostSource(result={"R1": {"ok": False, "captcha": True}}))
    app = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        tokens, uid = _register(client)
        h = _auth(tokens)
        _storage(pg_engine, uid).upsert_resume("R1", role="developer")
        r = client.post("/resumes/R1/boost", headers=h)
        assert r.status_code == 424
        assert r.json()["error"]["code"] == "needs_captcha"


def test_api_boost_unsupported(pg_engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_boost(monkeypatch, FakeBoostSource(exc=SourceNotSupported("boost не поддерживается")))
    app = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        tokens, uid = _register(client)
        h = _auth(tokens)
        _storage(pg_engine, uid).upsert_resume("R1", role="developer")
        r = client.post("/resumes/R1/boost", headers=h)
        assert r.status_code == 409
        assert r.json()["error"]["code"] == "source_unsupported"


def test_api_boost_not_found(pg_engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_boost(monkeypatch, FakeBoostSource())
    app = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        tokens, _ = _register(client)
        h = _auth(tokens)
        r = client.post("/resumes/R1/boost", headers=h)
        assert r.status_code == 404
        assert r.json()["error"]["code"] == "not_found"
