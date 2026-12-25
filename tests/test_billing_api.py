"""API-тесты биллинга: подписка, метринг, оплата (ЮKassa mock), топ-апы, webhook, enforcement.

Требуют Postgres (POSTGRES_* из conftest); пропускаются, если БД недоступна.
Схема (users + core-таблицы, включая subscription/processed_payments) создаётся
в фикстуре через create_all. ЮKassa — httpx.MockTransport (инжектится через
override get_yookassa). Webhook-тесты используют уникальные payment_id: дедуп
processed_payments глобальный (БД живёт между тестами сессии).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from backend.app.billing_service import activate_pro
from backend.app.config import get_settings
from backend.app.main import app
from backend.app.models import Base
from backend.app.ratelimit import reset_auth_limiter
from backend.app.routers.billing import get_yookassa
from backend.app.yookassa import YooKassaClient
from core.billing import PRO
from core.sql_schema import core_metadata
from core.storage.sql import SqlStorage
from core.workspace import Workspace

YK_SHOP = "test-shop-id"
YK_SECRET = "test-secret-key"
YK_BASE = "https://api.yookassa.ru/v3"


def _pg_url() -> str | None:
    host = os.environ.get("POSTGRES_HOST", "localhost")
    port = os.environ.get("POSTGRES_PORT", "5432")
    user = os.environ.get("POSTGRES_USER", "jobhunter")
    pwd = os.environ.get("POSTGRES_PASSWORD", "jobhunter")
    db = os.environ.get("POSTGRES_DB", "jobhunter_test")
    return f"postgresql+psycopg://{user}:{pwd}@{host}:{port}/{db}"


def _email() -> str:
    return f"user_{uuid.uuid4().hex[:12]}@example.com"


def _payment_response() -> dict:
    return {
        "id": "pay_mock_12345",
        "status": "pending",
        "amount": {"value": "990.00", "currency": "RUB"},
        "confirmation": {
            "type": "redirect",
            "return_url": "https://example.com/return",
        },
    }


def _receipt_response() -> dict:
    return {
        "id": "rcpt_mock_1",
        "status": "sent",
        "fiscal_document": {
            "fiscal_number": "12345",
            "fiscal_date": "2026-12-25T12:00:00+03:00",
            "iin": "770829000000",
            "fpr": "00000000000000000000000000",
        },
    }


def _yookassa_handler(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/v3/payments" and request.method == "POST":
        return httpx.Response(201, json=_payment_response())
    if request.url.path.startswith("/v3/receipts") and request.method == "POST":
        return httpx.Response(201, json=_receipt_response())
    return httpx.Response(404, json={"error": "not found"})


def _mock_yk() -> YooKassaClient:
    transport = httpx.MockTransport(_yookassa_handler)
    return YooKassaClient(YK_SHOP, YK_SECRET, base_url=YK_BASE, client=httpx.Client(transport=transport))


def _make_receipt_counter_handler(counter: list[dict], fail: bool = False):
    """Мок ЮKassa с захватом запросов к чекам (идемпотентность/сбои)."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v3/payments" and request.method == "POST":
            return httpx.Response(201, json=_payment_response())
        if request.url.path.startswith("/v3/receipts") and request.method == "POST":
            counter.append(json.loads(request.content))
            if fail:
                return httpx.Response(500, json={"error": "fiscal service unavailable"})
            return httpx.Response(201, json=_receipt_response())
        return httpx.Response(404, json={"error": "not found"})

    return handler


def _mock_yk_counter(counter: list[dict], fail: bool = False) -> YooKassaClient:
    transport = httpx.MockTransport(_make_receipt_counter_handler(counter, fail))
    return YooKassaClient(YK_SHOP, YK_SECRET, base_url=YK_BASE, client=httpx.Client(transport=transport))


def _make_override(counter: list[dict], fail: bool = False):
    def override():
        yk = _mock_yk_counter(counter, fail)
        try:
            yield yk
        finally:
            yk.close()

    return override


def _unconfigured_yk() -> YooKassaClient:
    return YooKassaClient("", "", base_url=YK_BASE)


def _override_mock_yk():
    yk = _mock_yk()
    try:
        yield yk
    finally:
        yk.close()


def _override_unconfigured_yk():
    yk = _unconfigured_yk()
    try:
        yield yk
    finally:
        yk.close()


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
    # Дедуп webhook (processed_payments) и чеки (receipts) глобальны (по
    # payment_id) и персистентны между прогонами: чистим, чтобы фиксированные
    # payment_id тестов не блокировали повторный запуск.
    with eng.begin() as conn:
        conn.execute(text("DELETE FROM processed_payments"))
        conn.execute(text("DELETE FROM receipts"))
    eng.dispose()


@pytest.fixture
def client(engine):
    reset_auth_limiter()
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _auth_header(tokens: dict) -> dict:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


def _register(client: TestClient) -> tuple[dict, int]:
    """Зарегистрировать пользователя; вернуть (tokens, user_id)."""
    r = client.post("/auth/register", json={"email": _email(), "password": "secret-pass-123"})
    assert r.status_code == 201, r.text
    tokens = r.json()
    me = client.get("/auth/me", headers=_auth_header(tokens)).json()
    return tokens, me["id"]


def _storage(user_id: int, engine) -> SqlStorage:
    return SqlStorage(Workspace(user_id=user_id, db_url=_pg_url()), engine=engine)


def _expire_trial(user_id: int, engine) -> None:
    st = _storage(user_id, engine)
    sub = st.load_subscription()
    sub["trial_ends_at"] = datetime.now(UTC) - timedelta(days=1)
    st.save_subscription(sub)


# ------------------------------------------------------------------ subscription
def test_subscription_trial_after_register(client, engine):
    tokens, _ = _register(client)
    r = client.get("/billing/subscription", headers=_auth_header(tokens))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["tier"] == "trial"
    assert body["active"] is True
    assert body["max_resumes"] == 1
    assert body["resume_count"] == 0
    assert body["pro_price_rub"] == get_settings().pro_price_rub


def test_subscription_unauthenticated(client):
    r = client.get("/billing/subscription")
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "unauthenticated"


# ------------------------------------------------------------------ usage
def test_usage(client, engine):
    tokens, _ = _register(client)
    r = client.get("/billing/usage", headers=_auth_header(tokens))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["resumes"] == 0
    assert body["cycles"] == 0
    assert body["applications"] == 0
    assert body["llm_tokens"] == 0
    assert body["token_balance"] == get_settings().trial_token_grant
    assert body["max_resumes"] == 1
    assert body["active"] is True


# ------------------------------------------------------------------ packages
def test_packages_list(client):
    r = client.get("/billing/packages")
    assert r.status_code == 200, r.text
    body = r.json()
    pkgs = body["packages"]
    assert len(pkgs) == len(get_settings().token_packages)
    for p in pkgs:
        assert set(p) == {"id", "tokens", "price_rub"}
        assert p["tokens"] > 0
        assert p["price_rub"] > 0


# ------------------------------------------------------------------ token grants
def test_trial_grants_tokens(client, engine):
    tokens, user_id = _register(client)
    st = _storage(user_id, engine)
    assert st.load_token_balance() == get_settings().trial_token_grant


def test_pro_grants_tokens(client, engine):
    tokens, user_id = _register(client)
    st = _storage(user_id, engine)
    before = st.load_token_balance()  # trial-начисление
    activate_pro(st)
    after = st.load_token_balance()
    assert after == before + get_settings().pro_token_grant


def test_pro_grant_idempotent(client, engine):
    tokens, user_id = _register(client)
    st = _storage(user_id, engine)
    before = st.load_token_balance()  # trial-начисление
    activate_pro(st)
    mid = st.load_token_balance()
    assert mid == before + get_settings().pro_token_grant
    activate_pro(st)  # повторная активация — токены не дублируются
    assert st.load_token_balance() == mid


# ------------------------------------------------------------------ subscribe
def test_subscribe_creates_payment(client, engine):
    tokens, _ = _register(client)
    app.dependency_overrides[get_yookassa] = _override_mock_yk
    r = client.post("/billing/subscribe", headers=_auth_header(tokens))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["payment_id"] == "pay_mock_12345"
    assert body["amount_rub"] == 990
    assert body["status"] == "pending"
    assert body["confirmation_url"] == "https://example.com/return"


def test_subscribe_not_configured(client, engine):
    tokens, _ = _register(client)
    app.dependency_overrides[get_yookassa] = _override_unconfigured_yk
    r = client.post("/billing/subscribe", headers=_auth_header(tokens))
    assert r.status_code == 503, r.text
    assert r.json()["error"]["code"] == "billing_not_configured"


def test_subscribe_already_pro(client, engine):
    tokens, user_id = _register(client)
    activate_pro(_storage(user_id, engine))
    app.dependency_overrides[get_yookassa] = _override_mock_yk
    r = client.post("/billing/subscribe", headers=_auth_header(tokens))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["already_pro"] is True
    assert body["subscription"]["tier"] == PRO


# ------------------------------------------------------------------ topup
def test_topup_creates_payment(client, engine):
    tokens, _ = _register(client)
    app.dependency_overrides[get_yookassa] = _override_mock_yk
    pkg = get_settings().token_packages[0]
    r = client.post("/billing/topup", json={"package_id": pkg.id}, headers=_auth_header(tokens))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["payment_id"] == "pay_mock_12345"
    assert body["package_id"] == pkg.id
    assert body["tokens"] == pkg.tokens
    assert body["amount_rub"] == pkg.price_rub
    assert body["status"] == "pending"
    assert body["confirmation_url"] == "https://example.com/return"


def test_topup_unknown_package(client, engine):
    tokens, _ = _register(client)
    app.dependency_overrides[get_yookassa] = _override_mock_yk
    r = client.post("/billing/topup", json={"package_id": "nope"}, headers=_auth_header(tokens))
    assert r.status_code == 400, r.text
    assert r.json()["error"]["code"] == "unknown_package"


def test_topup_not_configured(client, engine):
    tokens, _ = _register(client)
    app.dependency_overrides[get_yookassa] = _override_unconfigured_yk
    pkg = get_settings().token_packages[0]
    r = client.post("/billing/topup", json={"package_id": pkg.id}, headers=_auth_header(tokens))
    assert r.status_code == 503, r.text
    assert r.json()["error"]["code"] == "billing_not_configured"


# ------------------------------------------------------------------ webhook
def _webhook_body(user_id: int, payment_id: str = "pay_mock_12345") -> bytes:
    payload = {
        "event": "payment.succeeded",
        "object": {
            "id": payment_id,
            "status": "succeeded",
            "metadata": {
                "user_id": user_id,
                "purpose": "pro_subscription",
                "price_rub": get_settings().pro_price_rub,
            },
        },
    }
    return json.dumps(payload).encode("utf-8")


def _topup_webhook_body(
    user_id: int, payment_id: str, tokens: object, price_rub: int | None = None
) -> bytes:
    metadata: dict = {"user_id": user_id, "purpose": "token_topup", "tokens": tokens}
    if price_rub is not None:
        metadata["price_rub"] = price_rub
    payload = {
        "event": "payment.succeeded",
        "object": {
            "id": payment_id,
            "status": "succeeded",
            "metadata": metadata,
        },
    }
    return json.dumps(payload).encode("utf-8")


def _sign(body: bytes) -> str:
    return base64.b64encode(
        hmac.new(YK_SECRET.encode(), body, hashlib.sha512).digest()
    ).decode()


def test_webhook_valid_signature_activates_pro(client, engine):
    tokens, user_id = _register(client)
    body = _webhook_body(user_id)
    app.dependency_overrides[get_yookassa] = _override_mock_yk
    r = client.post(
        "/billing/webhook",
        content=body,
        headers={"Content-Type": "application/json", "X-Signature": _sign(body)},
    )
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True
    r2 = client.get("/billing/subscription", headers=_auth_header(tokens))
    assert r2.json()["tier"] == PRO
    assert r2.json()["active"] is True


def test_webhook_invalid_signature(client, engine):
    tokens, user_id = _register(client)
    body = _webhook_body(user_id)
    app.dependency_overrides[get_yookassa] = _override_mock_yk
    r = client.post(
        "/billing/webhook",
        content=body,
        headers={"Content-Type": "application/json", "X-Signature": "bogus-signature"},
    )
    assert r.status_code == 400, r.text
    assert r.json()["error"]["code"] == "invalid_signature"


def test_webhook_non_succeeded_event_ignored(client, engine):
    tokens, user_id = _register(client)
    payload = {
        "event": "payment.canceled",
        "object": {"id": "pay_x", "status": "canceled", "metadata": {"user_id": user_id}},
    }
    body = json.dumps(payload).encode("utf-8")
    app.dependency_overrides[get_yookassa] = _override_mock_yk
    r = client.post(
        "/billing/webhook",
        content=body,
        headers={"Content-Type": "application/json", "X-Signature": _sign(body)},
    )
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True
    # подписка не изменилась
    r2 = client.get("/billing/subscription", headers=_auth_header(tokens))
    assert r2.json()["tier"] == "trial"


def test_webhook_topup_grants_tokens(client, engine):
    tokens, user_id = _register(client)
    st = _storage(user_id, engine)
    before = st.load_token_balance()
    body = _topup_webhook_body(user_id, "pay_topup_1", "500000")  # строка, как в ЮKassa
    app.dependency_overrides[get_yookassa] = _override_mock_yk
    r = client.post(
        "/billing/webhook",
        content=body,
        headers={"Content-Type": "application/json", "X-Signature": _sign(body)},
    )
    assert r.status_code == 200, r.text
    assert st.load_token_balance() == before + 500000


def test_webhook_topup_idempotent(client, engine):
    tokens, user_id = _register(client)
    st = _storage(user_id, engine)
    before = st.load_token_balance()
    body = _topup_webhook_body(user_id, "pay_topup_2", 250000)
    app.dependency_overrides[get_yookassa] = _override_mock_yk
    for _ in range(2):  # повторная доставка того же события
        r = client.post(
            "/billing/webhook",
            content=body,
            headers={"Content-Type": "application/json", "X-Signature": _sign(body)},
        )
        assert r.status_code == 200, r.text
    assert st.load_token_balance() == before + 250000  # начислен один раз


def test_webhook_pro_idempotent(client, engine):
    tokens, user_id = _register(client)
    st = _storage(user_id, engine)
    before = st.load_token_balance()
    body = _webhook_body(user_id, payment_id="pay_pro_idem_1")
    app.dependency_overrides[get_yookassa] = _override_mock_yk
    for _ in range(2):
        r = client.post(
            "/billing/webhook",
            content=body,
            headers={"Content-Type": "application/json", "X-Signature": _sign(body)},
        )
        assert r.status_code == 200, r.text
    assert st.load_token_balance() == before + get_settings().pro_token_grant


def test_webhook_topup_bad_tokens_ignored(client, engine):
    tokens, user_id = _register(client)
    st = _storage(user_id, engine)
    before = st.load_token_balance()
    body = _topup_webhook_body(user_id, "pay_topup_3", "abc")
    app.dependency_overrides[get_yookassa] = _override_mock_yk
    r = client.post(
        "/billing/webhook",
        content=body,
        headers={"Content-Type": "application/json", "X-Signature": _sign(body)},
    )
    assert r.status_code == 200, r.text
    assert st.load_token_balance() == before  # нечисловой объём — без начисления


# ------------------------------------------------------------------ чеки (54-ФЗ)
def test_webhook_creates_receipt(client, engine):
    tokens, user_id = _register(client)
    st = _storage(user_id, engine)
    counter: list[dict] = []
    app.dependency_overrides[get_yookassa] = _make_override(counter)
    body = _webhook_body(user_id, payment_id="pay_receipt_1")
    r = client.post(
        "/billing/webhook",
        content=body,
        headers={"Content-Type": "application/json", "X-Signature": _sign(body)},
    )
    assert r.status_code == 200, r.text
    # Pro активирован
    assert st.load_subscription().get("tier") == PRO
    # Чек создан и сохранён (fiscal_document из шлюза)
    receipt = st.load_receipt("pay_receipt_1")
    assert receipt is not None
    assert receipt["status"] == "sent"
    assert receipt["receipt_id"] == "rcpt_mock_1"
    assert receipt["fiscal_number"] == "12345"
    # Один запрос к шлюзу; email покупателя и позиция Pro переданы
    assert len(counter) == 1
    assert counter[0]["customer"]["email"]
    assert counter[0]["items"][0]["name"] == "JobHunter Pro — подписка"


def test_webhook_receipt_idempotent(client, engine):
    tokens, user_id = _register(client)
    st = _storage(user_id, engine)
    counter: list[dict] = []
    app.dependency_overrides[get_yookassa] = _make_override(counter)
    body = _webhook_body(user_id, payment_id="pay_receipt_idem_1")
    for _ in range(2):  # повторная доставка того же события
        r = client.post(
            "/billing/webhook",
            content=body,
            headers={"Content-Type": "application/json", "X-Signature": _sign(body)},
        )
        assert r.status_code == 200, r.text
    # Чек создан один раз (дедуп по status=sent)
    assert len(counter) == 1
    receipt = st.load_receipt("pay_receipt_idem_1")
    assert receipt is not None
    assert receipt["status"] == "sent"


def test_webhook_receipt_failure_still_processes(client, engine):
    tokens, user_id = _register(client)
    st = _storage(user_id, engine)
    counter: list[dict] = []
    app.dependency_overrides[get_yookassa] = _make_override(counter, fail=True)
    body = _webhook_body(user_id, payment_id="pay_receipt_fail_1")
    r = client.post(
        "/billing/webhook",
        content=body,
        headers={"Content-Type": "application/json", "X-Signature": _sign(body)},
    )
    assert r.status_code == 200, r.text  # webhook не падает из-за сбоя чека
    # Pro всё равно активирован
    assert st.load_subscription().get("tier") == PRO
    # Чек помечен failed (с ошибкой)
    receipt = st.load_receipt("pay_receipt_fail_1")
    assert receipt is not None
    assert receipt["status"] == "failed"
    assert receipt["error"]
    assert len(counter) == 1


def test_webhook_topup_receipt(client, engine):
    tokens, user_id = _register(client)
    st = _storage(user_id, engine)
    counter: list[dict] = []
    app.dependency_overrides[get_yookassa] = _make_override(counter)
    body = _topup_webhook_body(user_id, "pay_topup_receipt_1", "500000", price_rub=990)
    r = client.post(
        "/billing/webhook",
        content=body,
        headers={"Content-Type": "application/json", "X-Signature": _sign(body)},
    )
    assert r.status_code == 200, r.text
    receipt = st.load_receipt("pay_topup_receipt_1")
    assert receipt is not None
    assert receipt["status"] == "sent"
    # Позиция чека — пакет токенов
    assert "токены" in counter[0]["items"][0]["name"].lower()


# ------------------------------------------------------------------ enforcement
def test_start_job_billing_required(client, engine):
    tokens, user_id = _register(client)
    _expire_trial(user_id, engine)
    r = client.post("/jobs", json={}, headers=_auth_header(tokens))
    assert r.status_code == 402, r.text
    assert r.json()["error"]["code"] == "billing_required"


def test_apply_billing_required(client, engine):
    tokens, user_id = _register(client)
    _expire_trial(user_id, engine)
    r = client.post(
        "/vacancies/123/apply",
        json={"resume": "R1"},
        headers=_auth_header(tokens),
    )
    assert r.status_code == 402, r.text
    assert r.json()["error"]["code"] == "billing_required"


def test_create_resume_billing_required(client, engine):
    tokens, _ = _register(client)
    # первый слот — разрешён (0 < 1)
    r1 = client.put("/resumes/R1", json={"role": "Go Developer"}, headers=_auth_header(tokens))
    assert r1.status_code == 200, r1.text
    # второй слот — блок (1 >= 1)
    r2 = client.put("/resumes/R2", json={"role": "AI Engineer"}, headers=_auth_header(tokens))
    assert r2.status_code == 402, r2.text
    assert r2.json()["error"]["code"] == "billing_required"


def test_update_existing_resume_allowed_when_expired(client, engine):
    tokens, user_id = _register(client)
    r1 = client.put("/resumes/R1", json={"role": "Go Developer"}, headers=_auth_header(tokens))
    assert r1.status_code == 200, r1.text
    _expire_trial(user_id, engine)
    # обновление существующего слота — не новый слот, биллинг не проверяется
    r2 = client.put("/resumes/R1", json={"role": "Senior Go Developer"}, headers=_auth_header(tokens))
    assert r2.status_code == 200, r2.text


# ------------------------------------------------------------------ self-host (open-core)
@pytest.fixture
def self_host(monkeypatch):
    """Режим self-host: BILLING_ENABLED=false (безлимит, шлюз не используется)."""
    monkeypatch.setenv("BILLING_ENABLED", "false")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_selfhost_subscription_synthetic_pro(client, engine, self_host):
    tokens, _ = _register(client)
    r = client.get("/billing/subscription", headers=_auth_header(tokens))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["tier"] == "pro"
    assert body["active"] is True
    assert body["billing_enabled"] is False
    assert body["max_resumes"] is None  # безлимит
    assert body["resume_count"] == 0
    assert body["pro_price_rub"] == 0


def test_selfhost_usage_unlimited(client, engine, self_host):
    tokens, _ = _register(client)
    r = client.get("/billing/usage", headers=_auth_header(tokens))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["max_resumes"] is None  # безлимит
    assert body["active"] is True
    assert body["billing_enabled"] is False


def test_selfhost_packages_empty(client, self_host):
    r = client.get("/billing/packages")
    assert r.status_code == 200, r.text
    assert r.json()["packages"] == []


def test_selfhost_subscribe_disabled(client, engine, self_host):
    tokens, _ = _register(client)
    r = client.post("/billing/subscribe", headers=_auth_header(tokens))
    assert r.status_code == 503, r.text
    assert r.json()["error"]["code"] == "billing_disabled"


def test_selfhost_topup_disabled(client, engine, self_host):
    tokens, _ = _register(client)
    r = client.post("/billing/topup", json={"package_id": "100k"}, headers=_auth_header(tokens))
    assert r.status_code == 503, r.text
    assert r.json()["error"]["code"] == "billing_disabled"


def test_selfhost_webhook_disabled(client, engine, self_host):
    tokens, user_id = _register(client)
    body = _webhook_body(user_id)
    r = client.post(
        "/billing/webhook",
        content=body,
        headers={"Content-Type": "application/json", "X-Signature": _sign(body)},
    )
    assert r.status_code == 503, r.text
    assert r.json()["error"]["code"] == "billing_disabled"


def test_selfhost_unlimited_resumes(client, engine, self_host):
    tokens, _ = _register(client)
    # self-host: безлимит — 3 слота резюме (trial в SaaS заблокировал бы 2-й)
    for i, role in enumerate(["Go Developer", "AI Engineer", "SRE"], start=1):
        r = client.put(f"/resumes/R{i}", json={"role": role}, headers=_auth_header(tokens))
        assert r.status_code == 200, r.text


def test_selfhost_limits_bypassed(client, engine, self_host):
    from backend.app.limits import (
        enforce_can_apply,
        enforce_can_create_resume,
        enforce_can_run_cycle,
    )
    tokens, user_id = _register(client)
    st = _storage(user_id, engine)
    _expire_trial(user_id, engine)  # даже с истёкшим trial — безлимит
    now = datetime.now(UTC)
    assert enforce_can_create_resume(st, resume_count=99, now=now) == (True, "")
    assert enforce_can_run_cycle(st, now=now) == (True, "")
    assert enforce_can_apply(st, now=now) == (True, "")


def test_saas_limits_enforced_when_billing_enabled(client, engine):
    from backend.app.limits import (
        enforce_can_apply,
        enforce_can_create_resume,
        enforce_can_run_cycle,
    )
    tokens, user_id = _register(client)
    st = _storage(user_id, engine)
    _expire_trial(user_id, engine)  # trial истёк → лимиты действуют
    now = datetime.now(UTC)
    ok, _ = enforce_can_create_resume(st, resume_count=1, now=now)
    assert ok is False  # 1 >= 1 (лимит trial)
    ok, _ = enforce_can_run_cycle(st, now=now)
    assert ok is False
    ok, _ = enforce_can_apply(st, now=now)
    assert ok is False
