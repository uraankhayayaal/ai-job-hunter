"""Клиент ЮKassa API v3: создание платежа + верификация webhook.

SaaS-надстройка (open-core): не требуется для self-host — отключается
флагом BILLING_ENABLED=false (владелец безлимитен).

Инжектится httpx.Client (в тестах — httpx.MockTransport), поэтому клиент
детерминированно тестируется без сети. Авторизация — HTTP Basic
(shop_id:secret_key). Webhook проверяется по X-Signature:
base64(HMAC-SHA512(secret_key, raw_body)).
"""
from __future__ import annotations

import base64
import hashlib
import hmac

import httpx


class YooKassaError(RuntimeError):
    """Ошибка запроса к ЮKassa (не-2xx или некорректный ответ)."""


class YooKassaClient:
    def __init__(
        self,
        shop_id: str,
        secret_key: str,
        base_url: str = "https://api.yookassa.ru/v3",
        client: httpx.Client | None = None,
    ) -> None:
        self._shop_id = shop_id
        self._secret_key = secret_key
        self._base_url = base_url.rstrip("/")
        self._client = client if client is not None else httpx.Client()
        self._owns_client = client is None

    @property
    def configured(self) -> bool:
        """Настроены ли креденшелы (shop_id + secret_key)."""
        return bool(self._shop_id and self._secret_key)

    def _headers(self, idempotency_key: str | None = None) -> dict[str, str]:
        token = base64.b64encode(f"{self._shop_id}:{self._secret_key}".encode()).decode()
        headers = {"Authorization": f"Basic {token}", "Content-Type": "application/json"}
        if idempotency_key:
            headers["Idempotence-Key"] = idempotency_key
        return headers

    def create_payment(
        self,
        amount_rub: int,
        description: str,
        metadata: dict,
        return_url: str,
        idempotency_key: str | None = None,
    ) -> dict:
        """Создать платёж (redirect-подтверждение). Возвращает объект платежа."""
        payload = {
            "amount": {"value": f"{amount_rub:.2f}", "currency": "RUB"},
            "capture": True,
            "description": description,
            "metadata": metadata,
            "confirmation": {"type": "redirect", "return_url": return_url},
        }
        resp = self._client.post(
            f"{self._base_url}/payments", json=payload, headers=self._headers(idempotency_key)
        )
        if resp.status_code >= 400:
            raise YooKassaError(f"ЮKassa create_payment: HTTP {resp.status_code}: {resp.text}")
        return resp.json()

    def create_receipt(
        self,
        payment_id: str,
        items: list[dict],
        customer: dict | None = None,
        idempotency_key: str | None = None,
    ) -> dict:
        """Создать фискальный онлайн-чек (54-ФЗ) для успешного платежа.

        `items` — позиции чека (name/price/quantity/vat_*); `customer` —
        данные покупателя (email/phone) для отправки копии чека. Возвращает
        объект чека (id, status, fiscal_document).
        """
        payload: dict = {
            "items": items,
            "payment": {"details": {"payment_id": payment_id}},
        }
        if customer:
            payload["customer"] = customer
        resp = self._client.post(
            f"{self._base_url}/receipts/cashbox/{self._shop_id}/online",
            json=payload,
            headers=self._headers(idempotency_key),
        )
        if resp.status_code >= 400:
            raise YooKassaError(f"ЮKassa create_receipt: HTTP {resp.status_code}: {resp.text}")
        return resp.json()

    def verify_webhook(self, raw_body: bytes, signature: str) -> bool:
        """Проверить подпись webhook (X-Signature) по сырому телу запроса."""
        expected = base64.b64encode(
            hmac.new(self._secret_key.encode(), raw_body, hashlib.sha512).digest()
        ).decode()
        return hmac.compare_digest(expected, signature)

    def close(self) -> None:
        if self._owns_client:
            self._client.close()
