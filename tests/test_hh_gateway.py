"""Тесты Task 5: подключение hh.ru (промежуточный вариант — общий браузер).

Unit: load_resumes_mapping (только слоты с hash, upper-ключи), build_source_kwargs
(шов для этапа 4), cdp_status (MockTransport: доступен/HTTP-ошибка/сбой),
public_view, test_connection.
Runner: default_cycle_fn передаёт resumes + cdp_url в get_source.
API: /hh/connection (POST/GET) + POST /hh/connection/test (изоляция по user_id,
валидация hash, тест CDP+слотов). Требуют Postgres; пропускаются, если БД недоступна.
"""
from __future__ import annotations

import itertools
import os
import random
import uuid
from collections.abc import Callable, Iterator

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from backend.app.config import Settings
from backend.app.hh_gateway import (
    MODE_SHARED_BROWSER,
    build_source,
    build_source_kwargs,
    build_sources,
    cdp_status,
    load_resumes_mapping,
    public_view,
)
from backend.app.hh_gateway import test_connection as hh_test_connection
from backend.app.main import create_app
from backend.app.models import Base
from backend.app.ratelimit import reset_auth_limiter
from backend.app.runner import JobRunner, default_cycle_fn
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


def _settings(**kw) -> Settings:
    base = dict(env="test", browser_cdp_url="http://cdp.test")
    base.update(kw)
    return Settings(**base)


class _WS:
    """Минимальный stub Workspace: SqlStorage использует только ws.user_id."""

    def __init__(self, user_id: int) -> None:
        self.user_id = user_id


def _storage(engine: Engine, uid: int) -> SqlStorage:
    return SqlStorage(_WS(uid), engine=engine)


def fast_fn(user_id: int, params: dict, engine: Engine, on_step) -> dict:
    on_step("search", "R1", {"total": 1})
    return {"ok": True}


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


def _patch_cdp(
    monkeypatch: pytest.MonkeyPatch,
    reachable: bool = True,
    version: str = "Chrome/131.0.0.0",
    error: str | None = None,
) -> None:
    def fake_cdp_status(settings, timeout: float = 5.0, transport=None) -> dict:
        return {"reachable": reachable, "version": version, "error": error}

    monkeypatch.setattr("backend.app.hh_gateway.cdp_status", fake_cdp_status)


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


# ================================================== load_resumes_mapping
def test_load_mapping_empty(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    assert load_resumes_mapping(st) == {}


def test_load_mapping_only_slots_with_hash(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    st.upsert_resume("R1", resume_hash="h1", title="Backend")
    st.upsert_resume("R2", role="pm")  # без hash -> не подключён
    m = load_resumes_mapping(st)
    assert "R1" in m
    assert "R2" not in m
    assert m["R1"]["hash"] == "h1"
    assert m["R1"]["title"] == "Backend"
    assert m["R1"]["text"] == ""


def test_load_mapping_uppercases_slot(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    st.upsert_resume("r1", resume_hash="h1")
    m = load_resumes_mapping(st)
    assert "R1" in m
    assert m["R1"]["hash"] == "h1"


# ===================================================== build_source_kwargs
def test_build_source_kwargs(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    st.upsert_resume("R1", resume_hash="h1", title="T1")
    s = _settings(browser_cdp_url="http://cdp.x")
    kw = build_source_kwargs(st, s)
    assert kw["cdp_url"] == "http://cdp.x"
    assert kw["resumes"]["R1"]["hash"] == "h1"
    assert kw["resumes"]["R1"]["title"] == "T1"


def test_build_source_kwargs_empty(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    kw = build_source_kwargs(st, _settings())
    assert kw["resumes"] == {}
    assert kw["cdp_url"] == "http://cdp.test"


# ============================================================== build_source
def test_build_source_hh(pg_engine: Engine) -> None:
    from core.sources.habr import HabrSource
    from core.sources.hh import HHSource

    st = _storage(pg_engine, _uid())
    s = _settings()
    src = build_source(st, s, name="hh")
    assert isinstance(src, HHSource)
    assert not isinstance(src, HabrSource)


def test_build_source_habr(pg_engine: Engine) -> None:
    from core.sources.habr import HabrSource
    from core.sources.hh import HHSource

    st = _storage(pg_engine, _uid())
    s = _settings()
    src = build_source(st, s, name="habr")
    assert isinstance(src, HabrSource)
    assert not isinstance(src, HHSource)


def test_build_source_getmatch(pg_engine: Engine) -> None:
    from core.sources.getmatch import GetMatchSource
    from core.sources.hh import HHSource

    st = _storage(pg_engine, _uid())
    s = _settings()
    src = build_source(st, s, name="getmatch")
    assert isinstance(src, GetMatchSource)
    assert not isinstance(src, HHSource)


# ============================================================ build_sources
def _capture_build_sources(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    captured: list[str] = []

    def fake(storage, settings, config=None, name="hh"):
        captured.append(name)
        return object()

    monkeypatch.setattr("backend.app.hh_gateway.build_source", fake)
    return captured


def test_build_sources_default_hh_only(
    pg_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured = _capture_build_sources(monkeypatch)
    st = _storage(pg_engine, _uid())
    srcs = build_sources(st, _settings())
    assert len(srcs) == 1
    assert captured == ["hh"]


def test_build_sources_both_enabled(
    pg_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured = _capture_build_sources(monkeypatch)
    st = _storage(pg_engine, _uid())
    st.save_user_settings("", {}, {"hh": True, "habr": True})
    srcs = build_sources(st, _settings())
    assert len(srcs) == 2
    assert captured == ["hh", "habr"]


def test_build_sources_habr_only(
    pg_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured = _capture_build_sources(monkeypatch)
    st = _storage(pg_engine, _uid())
    st.save_user_settings("", {}, {"hh": False, "habr": True})
    srcs = build_sources(st, _settings())
    assert len(srcs) == 1
    assert captured == ["habr"]


def test_build_sources_getmatch_enabled(
    pg_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured = _capture_build_sources(monkeypatch)
    st = _storage(pg_engine, _uid())
    st.save_user_settings("", {}, {"hh": True, "habr": False, "getmatch": True})
    srcs = build_sources(st, _settings())
    assert len(srcs) == 2
    assert captured == ["hh", "getmatch"]


def test_build_sources_all_three_enabled(
    pg_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured = _capture_build_sources(monkeypatch)
    st = _storage(pg_engine, _uid())
    st.save_user_settings("", {}, {"hh": True, "habr": True, "getmatch": True})
    srcs = build_sources(st, _settings())
    assert len(srcs) == 3
    assert captured == ["hh", "habr", "getmatch"]


def test_build_sources_all_disabled_falls_back_to_hh(
    pg_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured = _capture_build_sources(monkeypatch)
    st = _storage(pg_engine, _uid())
    st.save_user_settings("", {}, {"hh": False, "habr": False})
    srcs = build_sources(st, _settings())
    assert len(srcs) == 1
    assert captured == ["hh"]


# ============================================================== cdp_status
def test_cdp_status_reachable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"Browser": "Chrome/131.0.0.0"})

    r = cdp_status(_settings(), transport=httpx.MockTransport(handler))
    assert r["reachable"] is True
    assert r["version"] == "Chrome/131.0.0.0"
    assert r["error"] is None


def test_cdp_status_http_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    r = cdp_status(_settings(), transport=httpx.MockTransport(handler))
    assert r["reachable"] is False
    assert "HTTP 500" in (r["error"] or "")


def test_cdp_status_connection_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    r = cdp_status(_settings(), transport=httpx.MockTransport(handler))
    assert r["reachable"] is False
    assert "refused" in (r["error"] or "")


# ============================================================== public_view
def test_public_view_not_connected(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    v = public_view(st, _settings())
    assert v["connected"] is False
    assert v["mode"] == MODE_SHARED_BROWSER
    assert v["slots"] == {}
    assert "cdp" in v


def test_public_view_connected(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    st.upsert_resume("R1", resume_hash="h1", title="Backend")
    st.upsert_resume("R2", resume_hash="h2", title="PM")
    v = public_view(st, _settings())
    assert v["connected"] is True
    assert set(v["slots"]) == {"R1", "R2"}
    assert v["slots"]["R1"]["title"] == "Backend"
    assert v["slots"]["R1"]["has_hash"] is True


# =========================================================== test_connection
def test_test_connection_ok(pg_engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_cdp(monkeypatch, reachable=True)
    st = _storage(pg_engine, _uid())
    st.upsert_resume("R1", resume_hash="h1")
    r = hh_test_connection(st, _settings())
    assert r["ok"] is True
    assert r["mode"] == MODE_SHARED_BROWSER
    assert r["slots"] == ["R1"]
    assert r["errors"] == []


def test_test_connection_no_slots(pg_engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_cdp(monkeypatch, reachable=True)
    st = _storage(pg_engine, _uid())
    r = hh_test_connection(st, _settings())
    assert r["ok"] is False
    assert any("слот" in e for e in r["errors"])


def test_test_connection_cdp_down(pg_engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_cdp(monkeypatch, reachable=False, error="refused")
    st = _storage(pg_engine, _uid())
    st.upsert_resume("R1", resume_hash="h1")
    r = hh_test_connection(st, _settings())
    assert r["ok"] is False
    assert any("CDP" in e for e in r["errors"])


# ========================================================= runner wiring
def test_runner_passes_resumes_to_source(
    pg_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict = {}

    def fake_get_source(name: str, **kw) -> object:
        captured["name"] = name
        captured.update(kw)
        return object()

    monkeypatch.setattr("core.sources.get_source", fake_get_source)
    monkeypatch.setattr(
        "backend.app.runner.run_cycle", lambda *a, **kw: {"ok": True}
    )

    uid = _uid()
    st = _storage(pg_engine, uid)
    st.upsert_resume("R1", resume_hash="hash-123", title="Backend")

    report = default_cycle_fn(uid, {}, pg_engine, on_step=lambda *a: None)
    assert report == {"ok": True}
    assert captured["name"] == "hh"
    assert captured["resumes"]["R1"]["hash"] == "hash-123"
    assert captured["resumes"]["R1"]["title"] == "Backend"
    assert "cdp_url" in captured


def test_runner_no_resumes_when_not_connected(
    pg_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict = {}

    def fake_get_source(name: str, **kw) -> object:
        captured["name"] = name
        captured.update(kw)
        return object()

    monkeypatch.setattr("core.sources.get_source", fake_get_source)
    monkeypatch.setattr(
        "backend.app.runner.run_cycle", lambda *a, **kw: {"ok": True}
    )

    uid = _uid()
    default_cycle_fn(uid, {}, pg_engine, on_step=lambda *a: None)
    assert captured["resumes"] == {}


# ================================================================= API /hh
def test_api_hh_requires_auth(pg_engine: Engine) -> None:
    app, _ = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        assert client.get("/hh/connection").status_code == 401
        assert client.post("/hh/connection", json={}).status_code == 401
        assert client.post("/hh/connection/test").status_code == 401


def test_api_hh_get_default(
    pg_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_cdp(monkeypatch, reachable=True)
    app, _ = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        tokens, _ = _register(client)
        h = _auth(tokens)
        r = client.get("/hh/connection", headers=h)
        assert r.status_code == 200
        body = r.json()
        assert body["connected"] is False
        assert body["mode"] == MODE_SHARED_BROWSER
        assert body["slots"] == {}
        assert body["cdp"]["reachable"] is True


def test_api_hh_connect(
    pg_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_cdp(monkeypatch, reachable=True)
    app, _ = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        tokens, uid = _register(client)
        h = _auth(tokens)
        r = client.post(
            "/hh/connection",
            json={
                "resumes": {
                    "R1": {"hash": "hash-r1", "title": "Backend", "role": "developer"},
                    "R2": {"hash": "hash-r2", "title": "PM", "role": "pm"},
                }
            },
            headers=h,
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["connected"] is True
        assert set(body["slots"]) == {"R1", "R2"}
        assert body["slots"]["R1"]["title"] == "Backend"
        # GET подтверждает
        g = client.get("/hh/connection", headers=h).json()
        assert g["connected"] is True
        # в БД hash сохранён
        row = _storage(pg_engine, uid).load_resumes()
        assert row["R1"]["resume_hash"] == "hash-r1"
        assert row["R2"]["resume_hash"] == "hash-r2"


def test_api_hh_connect_validation(pg_engine: Engine) -> None:
    app, _ = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        tokens, _ = _register(client)
        h = _auth(tokens)
        # пустой hash -> 422 (min_length=1)
        r = client.post(
            "/hh/connection", json={"resumes": {"R1": {"hash": ""}}}, headers=h
        )
        assert r.status_code == 422
        # отсутствует hash -> 422 (обязательное поле)
        r2 = client.post(
            "/hh/connection", json={"resumes": {"R1": {}}}, headers=h
        )
        assert r2.status_code == 422


def test_api_hh_test_connection_no_slots(
    pg_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_cdp(monkeypatch, reachable=True)
    app, _ = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        tokens, _ = _register(client)
        h = _auth(tokens)
        r = client.post("/hh/connection/test", headers=h)
        assert r.status_code == 200
        body = r.json()
        assert body["ok"] is False
        assert any("слот" in e for e in body["errors"])


def test_api_hh_test_connection_ok(
    pg_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_cdp(monkeypatch, reachable=True)
    app, _ = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        tokens, _ = _register(client)
        h = _auth(tokens)
        client.post(
            "/hh/connection",
            json={"resumes": {"R1": {"hash": "h1"}}},
            headers=h,
        )
        r = client.post("/hh/connection/test", headers=h)
        assert r.status_code == 200
        body = r.json()
        assert body["ok"] is True
        assert body["slots"] == ["R1"]
        assert body["errors"] == []


def test_api_hh_test_connection_cdp_down(
    pg_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_cdp(monkeypatch, reachable=False, error="refused")
    app, _ = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        tokens, _ = _register(client)
        h = _auth(tokens)
        client.post(
            "/hh/connection",
            json={"resumes": {"R1": {"hash": "h1"}}},
            headers=h,
        )
        r = client.post("/hh/connection/test", headers=h)
        assert r.status_code == 200
        body = r.json()
        assert body["ok"] is False
        assert any("CDP" in e for e in body["errors"])


def test_api_hh_isolation(
    pg_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_cdp(monkeypatch, reachable=True)
    app, _ = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        tokens_a, _ = _register(client)
        tokens_b, _ = _register(client)
        h_a, h_b = _auth(tokens_a), _auth(tokens_b)
        client.post(
            "/hh/connection",
            json={"resumes": {"R1": {"hash": "hash-a"}}},
            headers=h_a,
        )
        # пользователь B не видит подключение A
        assert client.get("/hh/connection", headers=h_b).json()["connected"] is False
        # у A — подключено
        assert client.get("/hh/connection", headers=h_a).json()["connected"] is True


# ========================================================= API /hh/session
class _FakeSessionSource:
    """Фейковый источник с управляемым check_session()."""

    def __init__(self, result: dict | None = None, exc: Exception | None = None) -> None:
        self._result = result
        self._exc = exc

    def check_session(self) -> dict:
        if self._exc is not None:
            raise self._exc
        return self._result or {}


def _patch_session_source(
    monkeypatch: pytest.MonkeyPatch, source: object, relogin_calls: list | None = None
) -> None:
    def fake(storage, settings, config=None, name="hh"):
        return source

    monkeypatch.setattr("backend.app.routers.hh.build_source", fake)
    if relogin_calls is not None:
        monkeypatch.setattr(
            "backend.app.routers.hh.notify_relogin",
            lambda request, source_name: relogin_calls.append(source_name),
        )


def test_api_hh_session_requires_auth(pg_engine: Engine) -> None:
    app, _ = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        assert client.get("/hh/session").status_code == 401


def test_api_hh_session_logged_in(
    pg_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    relogin_calls: list[str] = []
    _patch_session_source(
        monkeypatch,
        _FakeSessionSource(
            result={"logged_in": True, "url": "https://hh.ru/applicant/negotiations"}
        ),
        relogin_calls,
    )
    app, _ = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        tokens, _ = _register(client)
        r = client.get("/hh/session", headers=_auth(tokens))
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["logged_in"] is True
        assert body["captcha"] is False
        assert body["url"] == "https://hh.ru/applicant/negotiations"
        assert "mode" in body
        assert "checked_at" in body
        assert relogin_calls == []  # сессия жива — алерт не нужен


def test_api_hh_session_expired(
    pg_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    relogin_calls: list[str] = []
    _patch_session_source(
        monkeypatch,
        _FakeSessionSource(result={"logged_in": False, "url": "https://passport.hh.ru/login"}),
        relogin_calls,
    )
    app, _ = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        tokens, _ = _register(client)
        r = client.get("/hh/session", headers=_auth(tokens))
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["logged_in"] is False
        assert body["url"] == "https://passport.hh.ru/login"
        assert relogin_calls == ["hh"]  # сессия истекла — событие + алерт


def test_api_hh_session_source_error(
    pg_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from core.sources.base import SourceError

    _patch_session_source(monkeypatch, _FakeSessionSource(exc=SourceError("CDP недоступен")))
    app, _ = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        tokens, _ = _register(client)
        r = client.get("/hh/session", headers=_auth(tokens))
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["logged_in"] is None  # проверка невозможна
        assert body["captcha"] is False
        assert "CDP" in body["error"]


def test_api_hh_session_captcha(
    pg_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from core.sources.base import CaptchaError

    _patch_session_source(monkeypatch, _FakeSessionSource(exc=CaptchaError("капча")))
    app, _ = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        tokens, _ = _register(client)
        r = client.get("/hh/session", headers=_auth(tokens))
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["logged_in"] is False
        assert body["captcha"] is True
        assert "капча" in body["error"]


def test_api_hh_session_unsupported(
    pg_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from core.sources.base import SourceNotSupported

    _patch_session_source(monkeypatch, _FakeSessionSource(exc=SourceNotSupported("нет метода")))
    app, _ = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        tokens, _ = _register(client)
        r = client.get("/hh/session", headers=_auth(tokens))
        assert r.status_code == 409
