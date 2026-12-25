"""Восстановление пароля (этап 5): request/confirm (httpx TestClient + test DB).

Требуют Postgres (POSTGRES_* из conftest); пропускаются, если БД недоступна.
Схема (users + password_reset_tokens + core-таблицы) создаётся в фикстуре
через create_all. SMTP подменяется: письма перехватываются в список.
"""
from __future__ import annotations

import hashlib
import os
import re
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from backend.app.main import app
from backend.app.models import Base
from backend.app.ratelimit import reset_auth_limiter
from core.sql_schema import core_metadata

_TOKEN_RE = re.compile(r"token=([A-Za-z0-9_-]+)")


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


@pytest.fixture
def sent(monkeypatch):
    """Перехват отправленных писем (SMTP не используется)."""
    captured: list[dict] = []

    def fake_send_email(settings, to, subject, body):
        captured.append({"to": to, "subject": subject, "body": body})

    monkeypatch.setattr("backend.app.routers.auth.send_email", fake_send_email)
    return captured


def _register(client: TestClient, email: str | None = None, password: str = "secret-pass-123") -> dict:
    email = email or _email()
    r = client.post("/auth/register", json={"email": email, "password": password})
    assert r.status_code == 201, r.text
    return r.json()


def _request_reset(client: TestClient, email: str) -> dict:
    r = client.post("/auth/password/reset/request", json={"email": email})
    assert r.status_code == 200, r.text
    return r.json()


def _extract_token(body: str) -> str:
    m = _TOKEN_RE.search(body)
    assert m, f"токен не найден в письме: {body}"
    return m.group(1)


def _confirm(client: TestClient, token: str, password: str = "new-password-456") -> dict:
    r = client.post(
        "/auth/password/reset/confirm", json={"token": token, "password": password}
    )
    return r


# ------------------------------------------------------------------ request
def test_reset_request_unknown_email_no_leak(client, sent):
    r = client.post("/auth/password/reset/request", json={"email": _email()})
    assert r.status_code == 200
    assert "письмо" in r.json()["message"]
    # письмо не отправляется: email не существует
    assert sent == []


def test_reset_request_creates_token_and_sends_email(client, sent):
    email = _email()
    _register(client, email)
    body = _request_reset(client, email)
    assert "письмо" in body["message"]
    assert len(sent) == 1
    assert sent[0]["to"] == email
    token = _extract_token(sent[0]["body"])
    assert len(token) >= 16


def test_reset_request_token_stored_as_hash(client, sent):
    email = _email()
    _register(client, email)
    _request_reset(client, email)
    token = _extract_token(sent[0]["body"])
    url = _pg_url()
    engine = create_engine(url, future=True)
    try:
        with engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT t.token_hash FROM password_reset_tokens t "
                    "JOIN users u ON u.id = t.user_id WHERE u.email = :email"
                ),
                {"email": email},
            ).fetchall()
        assert len(rows) == 1
        stored = rows[0][0]
        assert stored == hashlib.sha256(token.encode("utf-8")).hexdigest()
        assert stored != token  # сырой токен в БД не хранится
    finally:
        engine.dispose()


def test_reset_request_invalidates_previous_tokens(client, sent):
    email = _email()
    _register(client, email)
    _request_reset(client, email)
    first_token = _extract_token(sent[0]["body"])
    _request_reset(client, email)
    second_token = _extract_token(sent[1]["body"])
    assert first_token != second_token
    # старый токен инвалидирован (удалён)
    r = _confirm(client, first_token)
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "invalid_token"
    # новый токен работает
    r2 = _confirm(client, second_token)
    assert r2.status_code == 200


# ------------------------------------------------------------------ confirm
def test_reset_confirm_changes_password(client, sent):
    email = _email()
    _register(client, email)
    _request_reset(client, email)
    token = _extract_token(sent[0]["body"])
    r = _confirm(client, token, password="brand-new-pass-789")
    assert r.status_code == 200
    assert r.json()["message"] == "Пароль изменён"
    # старый пароль больше не работает
    r_old = client.post("/auth/login", json={"email": email, "password": "secret-pass-123"})
    assert r_old.status_code == 401
    # новый пароль работает
    r_new = client.post("/auth/login", json={"email": email, "password": "brand-new-pass-789"})
    assert r_new.status_code == 200


def test_reset_confirm_invalid_token(client, sent):
    email = _email()
    _register(client, email)
    r = _confirm(client, "garbage-token-value-1234567890")
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "invalid_token"


def test_reset_confirm_used_token_rejected(client, sent):
    email = _email()
    _register(client, email)
    _request_reset(client, email)
    token = _extract_token(sent[0]["body"])
    r1 = _confirm(client, token)
    assert r1.status_code == 200
    # повторное использование того же токена -> 400
    r2 = _confirm(client, token)
    assert r2.status_code == 400
    assert r2.json()["error"]["code"] == "invalid_token"


def test_reset_confirm_expired_token_rejected(client, sent):
    email = _email()
    _register(client, email)
    _request_reset(client, email)
    token = _extract_token(sent[0]["body"])
    url = _pg_url()
    engine = create_engine(url, future=True)
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE password_reset_tokens SET expires_at = now() - interval '1 hour' "
                    "WHERE token_hash = :h"
                ),
                {"h": hashlib.sha256(token.encode("utf-8")).hexdigest()},
            )
    finally:
        engine.dispose()
    r = _confirm(client, token)
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "invalid_token"


def test_reset_confirm_short_password_rejected(client, sent):
    email = _email()
    _register(client, email)
    _request_reset(client, email)
    token = _extract_token(sent[0]["body"])
    r = _confirm(client, token, password="short")
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "validation"


def test_reset_confirm_short_token_rejected(client):
    r = client.post(
        "/auth/password/reset/confirm", json={"token": "too-short", "password": "valid-pass-123"}
    )
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "validation"


# ------------------------------------------------------------------ каскад при удалении аккаунта
def test_reset_tokens_cascade_on_account_delete(client, sent):
    email = _email()
    tokens = _register(client, email)
    _request_reset(client, email)
    auth = {"Authorization": f"Bearer {tokens['access_token']}"}
    user_id = client.get("/auth/me", headers=auth).json()["id"]
    url = _pg_url()
    engine = create_engine(url, future=True)
    try:
        with engine.connect() as conn:
            before = conn.execute(
                text("SELECT count(*) FROM password_reset_tokens WHERE user_id = :uid"),
                {"uid": user_id},
            ).scalar()
        assert before == 1
        r = client.delete("/auth/account", headers=auth)
        assert r.status_code == 204
        with engine.connect() as conn:
            after = conn.execute(
                text("SELECT count(*) FROM password_reset_tokens WHERE user_id = :uid"),
                {"uid": user_id},
            ).scalar()
        assert after == 0
    finally:
        engine.dispose()
