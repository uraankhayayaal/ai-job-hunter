"""Тесты этапа 4 (Task 2–3): sidecar-гейтвей + API /hh/sidecar.

Unit (без БД): sidecar_status/start/stop/sync через httpx.MockTransport
(идемпотентный старт, инъекция state пула, маппинг ошибок 404/503/сбой,
токен X-Control-Token, эвристика hh-сессии). Fake pool вместо BrowserPool.
API (требуют Postgres, иначе skip): auth 401, pool-режим обязателен (409),
флоу start/sync с подменой гейтвея (изоляция по user_id).
"""
from __future__ import annotations

import itertools
import json
import os
import random
import uuid
from collections.abc import Iterator

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

import backend.app.sidecar_gateway as gw
from backend.app.config import Settings, get_settings
from backend.app.errors import ApiError
from backend.app.main import create_app
from backend.app.models import Base
from backend.app.ratelimit import reset_auth_limiter
from backend.app.runner import JobRunner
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
    base = dict(
        env="test",
        browser_cdp_url="http://cdp.test",
        browser_pool_enabled=True,
        browser_sidecar_control_url="http://sidecar.test",
    )
    base.update(kw)
    return Settings(**base)


class _WS:
    """Минимальный stub Workspace: SqlStorage использует только ws.user_id."""

    def __init__(self, user_id: int) -> None:
        self.user_id = user_id


def _storage(engine: Engine, uid: int) -> SqlStorage:
    return SqlStorage(_WS(uid), engine=engine)


class FakePool:
    """Фейк BrowserPool: только load_state/store_state (для гейтвея)."""

    def __init__(self, state: dict | None = None) -> None:
        self.state = state
        self.stored: list[tuple[int, dict]] = []

    def load_state(self, user_id: int) -> dict | None:
        return self.state

    def store_state(self, user_id: int, state: dict) -> None:
        self.stored.append((int(user_id), state))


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


def fast_fn(user_id: int, params: dict, engine: Engine, on_step) -> dict:
    on_step("search", "R1", {"total": 1})
    return {"ok": True}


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


@pytest.fixture
def pool_settings_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> Iterator[Settings]:
    """get_settings() с pool-режимом и изолированным state_dir (API-тесты)."""
    monkeypatch.setenv("BROWSER_POOL_ENABLED", "true")
    monkeypatch.setenv("BROWSER_STATE_DIR", str(tmp_path / "browser-state"))
    monkeypatch.setenv("BROWSER_SIDECAR_CONTROL_URL", "http://sidecar.test")
    get_settings.cache_clear()
    yield get_settings()
    get_settings.cache_clear()


# ================================================================ _hh_session
def test_hh_session_matches_hh_domain() -> None:
    state = {
        "cookies": [
            {"name": "a", "domain": ".hh.ru"},
            {"name": "b", "domain": "google.com"},
        ]
    }
    assert gw._hh_session(state) is True


def test_hh_session_bare_domain() -> None:
    assert gw._hh_session({"cookies": [{"name": "a", "domain": "hh.ru"}]}) is True


def test_hh_session_rejects_lookalike_domains() -> None:
    state = {
        "cookies": [
            {"name": "a", "domain": "not-hh.ru"},
            {"name": "b", "domain": "evilhh.ru"},
        ]
    }
    assert gw._hh_session(state) is False


def test_hh_session_no_cookies() -> None:
    assert gw._hh_session({}) is False
    assert gw._hh_session({"cookies": []}) is False


# ============================================================= sidecar_status
def test_status_running() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/sidecars"
        return httpx.Response(
            200,
            json={
                "active": 1,
                "max": 4,
                "sidecars": [
                    {
                        "user_id": 7,
                        "display": 100,
                        "vnc_port": 6000,
                        "cdp_port": 9300,
                        "ws_port": 9400,
                        "novnc_url": "http://127.0.0.1:9400/vnc.html",
                        "started_at": 1.0,
                    }
                ],
                "errors_total": 0,
            },
        )

    r = gw.sidecar_status(_settings(), 7, transport=httpx.MockTransport(handler))
    assert r["running"] is True
    assert r["novnc_url"] == "http://127.0.0.1:9400/vnc.html"
    assert "vnc_password" not in r


def test_status_not_running() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"active": 0, "max": 4, "sidecars": []})

    assert gw.sidecar_status(_settings(), 7, transport=httpx.MockTransport(handler)) == {
        "running": False
    }


def test_status_pool_mode_off() -> None:
    with pytest.raises(ApiError) as ei:
        gw.sidecar_status(_settings(browser_pool_enabled=False), 7)
    assert ei.value.status_code == 409
    assert ei.value.code == "conflict"


# ============================================================== sidecar_start
def test_start_no_state_no_injection() -> None:
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        return httpx.Response(201, json={"user_id": 7, "novnc_url": "u", "vnc_password": "p"})

    pool = FakePool(state=None)
    r = gw.sidecar_start(_settings(), 7, pool, transport=httpx.MockTransport(handler))
    assert calls == [("POST", "/sidecars/7")]
    assert r["vnc_password"] == "p"
    assert "state_injected" not in r


def test_start_with_state_injects() -> None:
    state = {"cookies": [{"name": "hh", "domain": ".hh.ru", "value": "x"}], "origins": []}
    bodies: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/sidecars/7":
            return httpx.Response(201, json={"user_id": 7, "novnc_url": "u"})
        bodies.append(request.content.decode("utf-8"))
        return httpx.Response(200, json={"injected": True})

    pool = FakePool(state=state)
    r = gw.sidecar_start(_settings(), 7, pool, transport=httpx.MockTransport(handler))
    assert r["state_injected"] is True
    assert len(bodies) == 1
    assert json.loads(bodies[0]) == state


def test_start_limit_upstream_503() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": "sidecar: лимит 4 достигнут"})

    with pytest.raises(ApiError) as ei:
        gw.sidecar_start(_settings(), 7, FakePool(), transport=httpx.MockTransport(handler))
    assert ei.value.status_code == 503
    assert ei.value.code == "limit"


def test_start_control_down() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    with pytest.raises(ApiError) as ei:
        gw.sidecar_start(
            _settings(), 7, FakePool(), transport=httpx.MockTransport(handler)
        )
    assert ei.value.status_code == 503
    assert ei.value.code == "browser_unavailable"


def test_start_sends_control_token() -> None:
    seen: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("X-Control-Token"))
        return httpx.Response(201, json={"user_id": 7})

    s = _settings(browser_sidecar_control_token="tok-123")
    gw.sidecar_start(s, 7, FakePool(), transport=httpx.MockTransport(handler))
    assert seen == ["tok-123"]


# ============================================================== sidecar_stop
def test_stop_running() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "DELETE"
        return httpx.Response(200, json={"stopped": True})

    assert gw.sidecar_stop(_settings(), 7, transport=httpx.MockTransport(handler)) == {
        "stopped": True
    }


def test_stop_not_running() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": "no sidecar"})

    assert gw.sidecar_stop(_settings(), 7, transport=httpx.MockTransport(handler)) == {
        "stopped": False
    }


# ============================================================== sidecar_sync
def test_sync_ok_saves_state_and_hh_session() -> None:
    state = {
        "cookies": [{"name": "hh_session", "domain": ".hh.ru", "value": "v"}],
        "origins": [],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/sidecars/7/state"
        return httpx.Response(200, json=state)

    pool = FakePool()
    r = gw.sidecar_sync(_settings(), 7, pool, transport=httpx.MockTransport(handler))
    assert r == {"saved": True, "hh_session": True}
    assert pool.stored == [(7, state)]


def test_sync_no_hh_cookies() -> None:
    state = {"cookies": [{"name": "a", "domain": "google.com"}], "origins": []}

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=state)

    pool = FakePool()
    r = gw.sidecar_sync(_settings(), 7, pool, transport=httpx.MockTransport(handler))
    assert r == {"saved": True, "hh_session": False}
    assert pool.stored == [(7, state)]


def test_sync_sidecar_not_running() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            404, json={"error": "sidecar: у юзера 7 нет запущенного sidecar"}
        )

    with pytest.raises(ApiError) as ei:
        gw.sidecar_sync(_settings(), 7, FakePool(), transport=httpx.MockTransport(handler))
    assert ei.value.status_code == 409
    assert ei.value.code == "conflict"


# ===================================================================== API
def test_api_sidecar_requires_auth(pg_engine: Engine) -> None:
    app, _ = _app_with(pg_engine)
    with TestClient(app) as client:
        assert client.get("/hh/sidecar").status_code == 401
        assert client.post("/hh/sidecar").status_code == 401
        assert client.delete("/hh/sidecar").status_code == 401
        assert client.post("/hh/sidecar/sync").status_code == 401


def _app_with(engine: Engine):
    runner = JobRunner(engine, cycle_fn=fast_fn)
    return create_app(runner=runner), runner


def test_api_sidecar_pool_mode_off(
    pg_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BROWSER_POOL_ENABLED", "false")
    get_settings.cache_clear()
    try:
        app, _ = _app_with(pg_engine)
        with TestClient(app) as client:
            tokens, _ = _register(client)
            h = _auth(tokens)
            assert client.get("/hh/sidecar", headers=h).status_code == 409
            assert client.post("/hh/sidecar", headers=h).status_code == 409
            assert client.delete("/hh/sidecar", headers=h).status_code == 409
            assert client.post("/hh/sidecar/sync", headers=h).status_code == 409
    finally:
        get_settings.cache_clear()


def test_api_sidecar_flow(
    pg_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
    pool_settings_env: Settings,
) -> None:
    captured: dict = {}

    def fake_status(settings, user_id, *, transport=None):
        captured["status_uid"] = user_id
        return {"running": True, "novnc_url": "http://127.0.0.1:9400/vnc.html"}

    def fake_start(settings, user_id, pool, *, transport=None):
        captured["start_uid"] = user_id
        return {
            "user_id": user_id,
            "novnc_url": "http://127.0.0.1:9400/vnc.html",
            "vnc_password": "secret-pw",
        }

    def fake_stop(settings, user_id, *, transport=None):
        captured["stop_uid"] = user_id
        return {"stopped": True}

    def fake_sync(settings, user_id, pool, *, transport=None):
        captured["sync_uid"] = user_id
        return {"saved": True, "hh_session": True}

    monkeypatch.setattr(gw, "sidecar_status", fake_status)
    monkeypatch.setattr(gw, "sidecar_start", fake_start)
    monkeypatch.setattr(gw, "sidecar_stop", fake_stop)
    monkeypatch.setattr(gw, "sidecar_sync", fake_sync)

    app, _ = _app_with(pg_engine)
    with TestClient(app) as client:
        tokens, uid = _register(client)
        h = _auth(tokens)

        r = client.get("/hh/sidecar", headers=h)
        assert r.status_code == 200, r.text
        assert r.json()["running"] is True
        assert captured["status_uid"] == uid

        r = client.post("/hh/sidecar", headers=h)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["vnc_password"] == "secret-pw"
        assert captured["start_uid"] == uid

        r = client.post("/hh/sidecar/sync", headers=h)
        assert r.status_code == 200, r.text
        assert r.json() == {"saved": True, "hh_session": True}
        assert captured["sync_uid"] == uid

        r = client.delete("/hh/sidecar", headers=h)
        assert r.status_code == 200, r.text
        assert r.json() == {"stopped": True}
        assert captured["stop_uid"] == uid


def test_api_sidecar_isolation(
    pg_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
    pool_settings_env: Settings,
) -> None:
    """Пользователь A не видит sidecar пользователя B (uid в гейтвее — свой)."""
    seen: dict[str, list[int]] = {}

    def fake_status(settings, user_id, *, transport=None):
        seen.setdefault("status", []).append(user_id)
        return {"running": False}

    def fake_start(settings, user_id, pool, *, transport=None):
        seen.setdefault("start", []).append(user_id)
        return {"user_id": user_id, "novnc_url": "u", "vnc_password": "p"}

    monkeypatch.setattr(gw, "sidecar_status", fake_status)
    monkeypatch.setattr(gw, "sidecar_start", fake_start)

    app, _ = _app_with(pg_engine)
    with TestClient(app) as client:
        tokens_a, uid_a = _register(client)
        tokens_b, uid_b = _register(client)
        h_a, h_b = _auth(tokens_a), _auth(tokens_b)
        assert uid_a != uid_b

        client.get("/hh/sidecar", headers=h_a)
        client.post("/hh/sidecar", headers=h_b)

        assert seen["status"] == [uid_a]
        assert seen["start"] == [uid_b]
