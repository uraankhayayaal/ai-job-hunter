"""API auth-тесты: register/login/refresh/me (httpx TestClient + test DB).

Требуют Postgres (POSTGRES_* из conftest); пропускаются, если БД недоступна.
Схема (users + core-таблицы) создаётся в фикстуре через create_all.
"""
from __future__ import annotations

import os
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from backend.app.main import app
from backend.app.models import Base
from backend.app.ratelimit import reset_auth_limiter
from core.sql_schema import core_metadata


def _pg_url() -> str | None:
    host = os.environ.get("POSTGRES_HOST", "localhost")
    port = os.environ.get("POSTGRES_PORT", "5432")
    user = os.environ.get("POSTGRES_USER", "jobhunter")
    pwd = os.environ.get("POSTGRES_PASSWORD", "jobhunter")
    db = os.environ.get("POSTGRES_DB", "jobhunter_test")
    return f"postgresql+psycopg://{user}:{pwd}@{host}:{port}/{db}"


def _email() -> str:
    return f"user_{uuid.uuid4().hex[:12]}@example.com"


@pytest.fixture
def client():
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
    with TestClient(app) as c:
        yield c
    engine.dispose()


def _register(client: TestClient, email: str | None = None, password: str = "secret-pass-123") -> dict:
    email = email or _email()
    r = client.post("/auth/register", json={"email": email, "password": password})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["token_type"] == "bearer"
    assert body["access_token"] and body["refresh_token"]
    return body


def _auth_header(tokens: dict) -> dict:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


# ------------------------------------------------------------------ register
def test_register_success(client):
    body = _register(client)
    assert body["access_token"]
    assert body["refresh_token"]


def test_register_duplicate_email(client):
    email = _email()
    _register(client, email)
    r = client.post("/auth/register", json={"email": email, "password": "secret-pass-123"})
    assert r.status_code == 409
    err = r.json()["error"]
    assert err["code"] == "email_taken"


def test_register_invalid_email(client):
    r = client.post("/auth/register", json={"email": "not-an-email", "password": "secret-pass-123"})
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "validation"


def test_register_short_password(client):
    r = client.post("/auth/register", json={"email": _email(), "password": "short"})
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "validation"


def test_register_consent_recorded(client):
    # Явное согласие фиксируется: consent_at + consent_tos_version в /auth/me.
    r = client.post(
        "/auth/register",
        json={"email": _email(), "password": "secret-pass-123", "consent": True},
    )
    assert r.status_code == 201
    me = client.get("/auth/me", headers=_auth_header(r.json())).json()
    assert me["consent_at"] is not None
    assert me["consent_tos_version"] is not None


def test_register_consent_false_rejected(client):
    # Явный отказ от согласия (152-ФЗ) -> 422 validation.
    r = client.post(
        "/auth/register",
        json={"email": _email(), "password": "secret-pass-123", "consent": False},
    )
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "validation"


# ------------------------------------------------------------------ login
def test_login_success(client):
    email = _email()
    _register(client, email)
    r = client.post("/auth/login", json={"email": email, "password": "secret-pass-123"})
    assert r.status_code == 200
    body = r.json()
    assert body["access_token"] and body["refresh_token"]


def test_login_wrong_password(client):
    email = _email()
    _register(client, email)
    r = client.post("/auth/login", json={"email": email, "password": "wrong-password-1"})
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "invalid_credentials"


def test_login_unknown_email(client):
    r = client.post("/auth/login", json={"email": _email(), "password": "secret-pass-123"})
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "invalid_credentials"


# ------------------------------------------------------------------ refresh
def test_refresh_success(client):
    tokens = _register(client)
    r = client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert r.status_code == 200
    body = r.json()
    assert body["access_token"] and body["refresh_token"]


def test_refresh_invalid_token(client):
    r = client.post("/auth/refresh", json={"refresh_token": "garbage.token.here"})
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "invalid_refresh"


def test_refresh_with_access_token_rejected(client):
    tokens = _register(client)
    # access-токен не подходит для refresh (неверный тип)
    r = client.post("/auth/refresh", json={"refresh_token": tokens["access_token"]})
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "invalid_refresh"


# ------------------------------------------------------------------ me
def test_me_returns_user(client):
    tokens = _register(client)
    r = client.get("/auth/me", headers=_auth_header(tokens))
    assert r.status_code == 200
    body = r.json()
    assert body["email"].endswith("@example.com")
    assert body["role"] == "developer"
    assert body["id"] > 0


def test_me_unauthenticated(client):
    r = client.get("/auth/me")
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "unauthenticated"


def test_me_invalid_token(client):
    r = client.get("/auth/me", headers={"Authorization": "Bearer bad.token.value"})
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "unauthenticated"


# ------------------------------------------------------------------ формат ошибок
def test_error_format_unified(client):
    r = client.get("/auth/me")
    body = r.json()
    assert set(body.keys()) == {"error"}
    assert set(body["error"].keys()) == {"code", "message"}


def test_rate_limit_on_auth(client):
    # лимит 20/мин на IP: 20 запросов ок, 21-й -> 429
    for _ in range(20):
        assert client.post("/auth/login", json={"email": _email(), "password": "x"}).status_code in (401, 422)
    r = client.post("/auth/login", json={"email": _email(), "password": "x"})
    assert r.status_code == 429
    assert r.json()["error"]["code"] == "rate_limited"


# ------------------------------------------------------------------ удаление аккаунта (152-ФЗ)
def test_delete_account_cascade(client):
    email = _email()
    tokens = _register(client, email)
    user_id = client.get("/auth/me", headers=_auth_header(tokens)).json()["id"]

    url = _pg_url()
    engine = create_engine(url, future=True)
    try:
        # Строка в core-таблице, чтобы проверить каскад.
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO vacancies (user_id, source, id, resume_slot, company) "
                    "VALUES (:uid, 'hh', 'vac_del_1', 'R1', 'TestCo')"
                ),
                {"uid": user_id},
            )
        with engine.connect() as conn:
            before = conn.execute(
                text("SELECT count(*) FROM vacancies WHERE user_id = :uid"),
                {"uid": user_id},
            ).scalar()
        assert before == 1

        r = client.delete("/auth/account", headers=_auth_header(tokens))
        assert r.status_code == 204

        # Пользователь удалён: повторный логин не проходит.
        r2 = client.post("/auth/login", json={"email": email, "password": "secret-pass-123"})
        assert r2.status_code == 401

        # Каскад: данные в core-таблице удалены.
        with engine.connect() as conn:
            after = conn.execute(
                text("SELECT count(*) FROM vacancies WHERE user_id = :uid"),
                {"uid": user_id},
            ).scalar()
        assert after == 0
    finally:
        engine.dispose()


def test_delete_account_unauthenticated(client):
    r = client.delete("/auth/account")
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "unauthenticated"
