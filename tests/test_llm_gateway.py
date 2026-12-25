"""Тесты Task 4: LLM Gateway (BYO).

Unit: LLMClient.total_tokens (накопление токенов), test_connection (MockTransport),
gateway-функции на SqlStorage (save/clear/public_view/build_llm_client/usage).
API: /settings/llm (GET/PUT/DELETE) + POST /settings/llm/test (изоляция по user_id,
ключ не возвращается, расшифровка сохранённого ключа в test-вызове).
Требуют Postgres; пропускаются, если БД недоступна.
"""
from __future__ import annotations

import itertools
import os
import random
import uuid
from collections.abc import Callable, Iterator
from datetime import date

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from backend.app.config import Settings
from backend.app.llm_gateway import (
    LLMConfigError,
    build_llm_client,
    deduct_balance,
    public_view,
    record_cycle_usage,
    save_settings,
    usage_today,
)
from backend.app.llm_gateway import test_connection as llm_test_connection
from backend.app.main import create_app
from backend.app.models import Base
from backend.app.ratelimit import reset_auth_limiter
from backend.app.runner import JobRunner
from core.dates import today_str
from core.llm.client import LLMClient
from core.llm.crypto import decrypt_key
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


# Случайная база на процесс: тестовая БД персистентна, uid не должны
# коллизировать с остатками предыдущих прогонов.
_UID = itertools.count(random.randint(1_000_000, 9_999_999))


def _uid() -> int:
    return next(_UID)


_FERNET_KEY = Fernet.generate_key().decode()


def _settings(**kw) -> Settings:
    base = dict(env="test", fernet_key=_FERNET_KEY, llm_daily_token_limit=0)
    base.update(kw)
    return Settings(**base)


class _WS:
    """Минимальный stub Workspace: SqlStorage использует только ws.user_id."""

    def __init__(self, user_id: int) -> None:
        self.user_id = user_id


def _storage(engine: Engine, uid: int) -> SqlStorage:
    return SqlStorage(_WS(uid), engine=engine)


def _today() -> date:
    return date.fromisoformat(today_str())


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


# ==================================================== LLMClient.total_tokens
def test_llm_total_tokens_openai() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "hi"}}],
                  "usage": {"total_tokens": 42}},
        )

    client = LLMClient(
        provider="openai", api_key="sk-x", model="gpt-4o",
        transport=httpx.MockTransport(handler),
    )
    client.chat([{"role": "user", "content": "a"}])
    assert client.total_tokens == 42
    client.chat([{"role": "user", "content": "b"}])
    assert client.total_tokens == 84


def test_llm_total_tokens_anthropic() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"content": [{"type": "text", "text": "hi"}],
                  "usage": {"input_tokens": 10, "output_tokens": 5}},
        )

    client = LLMClient(
        provider="anthropic", api_key="sk-x", model="claude",
        transport=httpx.MockTransport(handler),
    )
    client.chat([{"role": "user", "content": "a"}])
    assert client.total_tokens == 15


def test_llm_total_tokens_no_usage() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "hi"}}]}
        )

    client = LLMClient(
        provider="openai", api_key="sk-x", model="gpt-4o",
        transport=httpx.MockTransport(handler),
    )
    client.chat([{"role": "user", "content": "a"}])
    assert client.total_tokens == 0


# ============================================================== test_connection
def test_connection_no_key() -> None:
    r = llm_test_connection(provider="openai", api_key=None)
    assert r["ok"] is False
    assert "ключ" in r["error"]


def test_connection_bad_provider() -> None:
    r = llm_test_connection(provider="google", api_key="sk-x")
    assert r["ok"] is False
    assert "провайдер" in r["error"]


def test_connection_openai_success() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "pong"}}],
                  "usage": {"total_tokens": 7}},
        )

    r = llm_test_connection(
        provider="openai", model="gpt-4o-mini", api_key="sk-x",
        transport=httpx.MockTransport(handler),
    )
    assert r["ok"] is True
    assert r["reply"] == "pong"
    assert r["model"] == "gpt-4o-mini"


def test_connection_openai_http_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "boom"})

    r = llm_test_connection(
        provider="openai", model="gpt-4o-mini", api_key="sk-x",
        transport=httpx.MockTransport(handler),
    )
    assert r["ok"] is False
    assert "HTTP 500" in r["error"]


def test_connection_anthropic_success() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"content": [{"type": "text", "text": "pong"}],
                  "usage": {"input_tokens": 1, "output_tokens": 1}},
        )

    r = llm_test_connection(
        provider="anthropic", model="claude-3", api_key="sk-x",
        transport=httpx.MockTransport(handler),
    )
    assert r["ok"] is True
    assert r["reply"] == "pong"


# ================================================== gateway (SqlStorage)
def test_save_and_load_roundtrip(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    s = _settings()
    save_settings(
        st, s, provider="openai", base_url="https://x", model="gpt-4o",
        api_key="sk-secret",
    )
    row = st.load_llm_settings()
    assert row is not None
    assert row["provider"] == "openai"
    assert row["base_url"] == "https://x"
    assert row["model"] == "gpt-4o"
    # ключ зашифрован, не plaintext
    assert row["api_key_encrypted"] != "sk-secret"
    assert "sk-secret" not in row["api_key_encrypted"]
    assert decrypt_key(row["api_key_encrypted"], s.fernet_key) == "sk-secret"


def test_save_preserves_existing_key(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    s = _settings()
    save_settings(st, s, provider="openai", model="m1", api_key="sk-first")
    first = st.load_llm_settings()["api_key_encrypted"]
    # api_key=None -> сохранить существующий ключ
    save_settings(st, s, provider="openai", model="m2", api_key=None)
    row = st.load_llm_settings()
    assert row["model"] == "m2"
    assert row["api_key_encrypted"] == first


def test_save_clears_key(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    s = _settings()
    save_settings(st, s, provider="openai", model="m1", api_key="sk-first")
    save_settings(st, s, provider="openai", model="m2", api_key="")
    row = st.load_llm_settings()
    assert row["api_key_encrypted"] is None


def test_save_bad_provider(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    with pytest.raises(LLMConfigError):
        save_settings(st, _settings(), provider="google", api_key="sk-x")


def test_save_no_fernet_key(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    with pytest.raises(LLMConfigError):
        save_settings(st, _settings(fernet_key=""), provider="openai", api_key="sk-x")


def test_public_view_no_settings(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    v = public_view(st, _settings())
    assert v["has_key"] is False
    assert v["deterministic"] is True
    assert v["deterministic_reason"] == "no_key"
    assert v["provider"] == "openai"
    assert v["tokens_used_today"] == 0


def test_public_view_with_key(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    s = _settings()
    save_settings(st, s, provider="anthropic", model="claude", api_key="sk-x")
    v = public_view(st, s)
    assert v["has_key"] is True
    assert v["deterministic"] is False
    assert v["deterministic_reason"] is None
    assert v["provider"] == "anthropic"
    assert v["model"] == "claude"


def test_public_view_token_limit(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    s = _settings(llm_daily_token_limit=100)
    save_settings(st, s, provider="openai", model="m", api_key="sk-x")
    st.add_llm_usage(_today(), 150)  # превышение лимита
    v = public_view(st, s)
    assert v["has_key"] is True
    assert v["deterministic"] is True
    assert v["deterministic_reason"] == "token_limit"
    assert v["tokens_used_today"] == 150


def test_build_client_no_key(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    sel = build_llm_client(st, _settings())
    assert sel.client is None
    assert sel.reason == "no_key"
    assert sel.source is None


def test_build_client_ok(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    s = _settings()
    save_settings(
        st, s, provider="anthropic", base_url="https://api.anthropic.com",
        model="claude-3", api_key="sk-real",
    )
    sel = build_llm_client(st, s)
    assert sel.reason == "ok"
    assert sel.source == "byo"
    assert sel.client is not None
    assert sel.client.enabled is True
    assert sel.client.provider == "anthropic"
    assert sel.client.model == "claude-3"
    assert sel.client.base_url == "https://api.anthropic.com"
    assert sel.client.api_key == "sk-real"


def test_build_client_token_limit(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    s = _settings(llm_daily_token_limit=10)
    save_settings(st, s, provider="openai", model="m", api_key="sk-x")
    st.add_llm_usage(_today(), 10)
    sel = build_llm_client(st, s)
    assert sel.client is None
    assert sel.reason == "token_limit"
    assert sel.source is None


def test_build_client_corrupted_key(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    other = Fernet.generate_key().decode()
    # ключ зашифрован другим Fernet-ключом -> при чтении CryptoError -> no_key
    # (платформа недоступна в _settings() -> fallback не срабатывает)
    save_settings(st, _settings(fernet_key=other), provider="openai", model="m",
                  api_key="sk-x")
    sel = build_llm_client(st, _settings())
    assert sel.client is None
    assert sel.reason == "no_key"
    assert sel.source is None


def test_build_client_platform(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    s = _settings(platform_llm_api_key="sk-platform", platform_llm_model="gpt-4o")
    st.add_tokens(1000)  # ненулевой баланс
    sel = build_llm_client(st, s)
    assert sel.reason == "ok"
    assert sel.source == "platform"
    assert sel.client is not None
    assert sel.client.provider == "openai"
    assert sel.client.model == "gpt-4o"
    assert sel.client.api_key == "sk-platform"


def test_build_client_platform_no_tokens(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    s = _settings(platform_llm_api_key="sk-platform", platform_llm_model="gpt-4o")
    # баланс 0 -> no_tokens
    sel = build_llm_client(st, s)
    assert sel.client is None
    assert sel.reason == "no_tokens"
    assert sel.source is None


def test_build_client_byo_priority(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    s = _settings(platform_llm_api_key="sk-platform", platform_llm_model="gpt-4o")
    save_settings(st, s, provider="anthropic", model="claude", api_key="sk-byo")
    st.add_tokens(1000)
    sel = build_llm_client(st, s)
    assert sel.reason == "ok"
    assert sel.source == "byo"  # BYO имеет приоритет над платформой
    assert sel.client is not None
    assert sel.client.provider == "anthropic"
    assert sel.client.api_key == "sk-byo"


def test_build_client_corrupted_key_falls_back_to_platform(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    other = Fernet.generate_key().decode()
    save_settings(st, _settings(fernet_key=other), provider="openai", model="m",
                  api_key="sk-x")
    s = _settings(platform_llm_api_key="sk-platform", platform_llm_model="gpt-4o")
    st.add_tokens(1000)
    sel = build_llm_client(st, s)
    assert sel.reason == "ok"
    assert sel.source == "platform"  # повреждённый BYO -> fallback на платформу
    assert sel.client is not None
    assert sel.client.api_key == "sk-platform"


def test_deduct_balance(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())

    class FakeLLM:
        total_tokens = 100

    st.add_tokens(1000)
    assert deduct_balance(st, FakeLLM()) == 900
    assert st.load_token_balance() == 900


def test_deduct_balance_floor_zero(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())

    class FakeLLM:
        total_tokens = 5000

    st.add_tokens(1000)
    assert deduct_balance(st, FakeLLM()) == 0  # floor 0
    assert st.load_token_balance() == 0


def test_deduct_balance_no_tokens(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())

    class EmptyLLM:
        pass

    st.add_tokens(500)
    assert deduct_balance(st, EmptyLLM()) == 500  # без токенов — баланс не тронут
    assert st.load_token_balance() == 500


def test_public_view_platform(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())
    s = _settings(platform_llm_api_key="sk-platform", platform_llm_model="gpt-4o")
    st.add_tokens(500)
    v = public_view(st, s)
    assert v["has_key"] is False
    assert v["deterministic"] is False
    assert v["deterministic_reason"] is None
    assert v["source"] == "platform"
    assert v["platform_available"] is True
    assert v["token_balance"] == 500


def test_record_cycle_usage(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())

    class FakeLLM:
        total_tokens = 321

    assert record_cycle_usage(st, FakeLLM()) == 321
    assert usage_today(st) == 321
    # повторный вызов — инкремент
    assert record_cycle_usage(st, FakeLLM()) == 642
    assert usage_today(st) == 642


def test_record_cycle_usage_no_tokens(pg_engine: Engine) -> None:
    st = _storage(pg_engine, _uid())

    class EmptyLLM:
        pass

    assert record_cycle_usage(st, EmptyLLM()) == 0
    assert usage_today(st) == 0


# ================================================================ API /settings
def test_api_get_llm_default(pg_engine: Engine) -> None:
    app, _ = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        tokens, _ = _register(client)
        h = _auth(tokens)
        r = client.get("/settings/llm", headers=h)
        assert r.status_code == 200
        body = r.json()
        assert body["has_key"] is False
        assert body["deterministic"] is True
        assert body["deterministic_reason"] == "no_key"


def test_api_put_and_get_llm(pg_engine: Engine) -> None:
    app, _ = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        tokens, uid = _register(client)
        h = _auth(tokens)
        r = client.put(
            "/settings/llm",
            json={"provider": "openai", "base_url": "https://x",
                  "model": "gpt-4o", "api_key": "sk-secret"},
            headers=h,
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["has_key"] is True
        assert body["provider"] == "openai"
        assert body["model"] == "gpt-4o"
        assert body["base_url"] == "https://x"
        # ключ не возвращается API
        assert "api_key" not in body
        assert "sk-secret" not in r.text
        # GET подтверждает
        assert client.get("/settings/llm", headers=h).json()["has_key"] is True
        # в БД ключ зашифрован
        row = _storage(pg_engine, uid).load_llm_settings()
        assert row is not None
        assert row["api_key_encrypted"] != "sk-secret"


def test_api_put_preserve_key(pg_engine: Engine) -> None:
    app, _ = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        tokens, uid = _register(client)
        h = _auth(tokens)
        client.put(
            "/settings/llm",
            json={"provider": "openai", "model": "m1", "api_key": "sk-first"},
            headers=h,
        )
        first = _storage(pg_engine, uid).load_llm_settings()["api_key_encrypted"]
        # без api_key в теле -> сохранить существующий ключ
        r = client.put("/settings/llm", json={"model": "m2"}, headers=h)
        assert r.status_code == 200, r.text
        row = _storage(pg_engine, uid).load_llm_settings()
        assert row["model"] == "m2"
        assert row["api_key_encrypted"] == first


def test_api_delete_llm(pg_engine: Engine) -> None:
    app, _ = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        tokens, uid = _register(client)
        h = _auth(tokens)
        client.put("/settings/llm", json={"provider": "openai", "api_key": "sk-x"},
                   headers=h)
        r = client.delete("/settings/llm", headers=h)
        assert r.status_code == 200
        assert r.json() == {"ok": True}
        assert client.get("/settings/llm", headers=h).json()["has_key"] is False
        assert _storage(pg_engine, uid).load_llm_settings() is None


def test_api_llm_test_no_key(pg_engine: Engine) -> None:
    app, _ = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        tokens, _ = _register(client)
        h = _auth(tokens)
        r = client.post("/settings/llm/test", headers=h)
        assert r.status_code == 200
        body = r.json()
        assert body["ok"] is False
        assert "ключ" in body["error"]


def test_api_llm_test_uses_saved_key(monkeypatch: pytest.MonkeyPatch,
                                      pg_engine: Engine) -> None:
    calls: dict = {}

    def fake_test_connection(**kwargs) -> dict:
        calls.update(kwargs)
        return {"ok": True, "model": kwargs.get("model") or "", "reply": "pong"}

    monkeypatch.setattr(
        "backend.app.routers.settings.test_connection", fake_test_connection
    )
    app, _ = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        tokens, _ = _register(client)
        h = _auth(tokens)
        client.put(
            "/settings/llm",
            json={"provider": "openai", "model": "gpt-4o-mini",
                  "api_key": "sk-saved"},
            headers=h,
        )
        # без тела -> сохранённые настройки + расшифрованный ключ
        r = client.post("/settings/llm/test", headers=h)
        assert r.status_code == 200
        assert r.json()["ok"] is True
        assert calls["api_key"] == "sk-saved"  # расшифрован, не шифртекст
        assert calls["model"] == "gpt-4o-mini"
        assert calls["provider"] == "openai"
        # inline-ключ и модель переопределяют сохранённые
        r2 = client.post(
            "/settings/llm/test",
            json={"api_key": "sk-inline", "model": "gpt-4o"},
            headers=h,
        )
        assert r2.status_code == 200
        assert calls["api_key"] == "sk-inline"
        assert calls["model"] == "gpt-4o"


def test_api_llm_isolation(pg_engine: Engine) -> None:
    app, _ = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        tokens_a, _ = _register(client)
        tokens_b, _ = _register(client)
        h_a, h_b = _auth(tokens_a), _auth(tokens_b)
        client.put("/settings/llm",
                   json={"provider": "openai", "api_key": "sk-a"}, headers=h_a)
        # пользователь B не видит ключ A
        assert client.get("/settings/llm", headers=h_b).json()["has_key"] is False
        # у A — есть
        assert client.get("/settings/llm", headers=h_a).json()["has_key"] is True


def test_api_llm_requires_auth(pg_engine: Engine) -> None:
    app, _ = _app_with(pg_engine, fast_fn)
    with TestClient(app) as client:
        assert client.get("/settings/llm").status_code == 401
        assert client.put("/settings/llm", json={}).status_code == 401
        assert client.delete("/settings/llm").status_code == 401
        assert client.post("/settings/llm/test").status_code == 401
