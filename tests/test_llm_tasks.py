"""Тесты LLM-слоя: crypto (Fernet), client (OpenAI/Anthropic, детерминированный
режим, parse_json), tasks (классификация/cover letter/критика/сводка) с mock-LLM.
"""
from __future__ import annotations

import json

import httpx
import pytest
from cryptography.fernet import Fernet

from core.llm.client import LLMClient, LLMError, parse_json
from core.llm.crypto import CryptoError, decrypt_key, encrypt_key
from core.llm.tasks import (
    classify_vacancies,
    critique_resume,
    summarize_requirements,
    write_cover_letter,
)

FERNET_KEY = Fernet.generate_key().decode()


class MockLLM:
    """Duck-typed mock LLM-клиента (fixed JSON/text responses)."""

    def __init__(self, *, enabled: bool = True, json_results=None,
                 text_result: str = "", error: Exception | None = None) -> None:
        self.enabled = enabled
        self._json_results = list(json_results or [])
        self._text = text_result
        self._error = error
        self.calls = 0

    def chat(self, messages):
        self.calls += 1
        if self._error:
            raise self._error
        return self._text

    def chat_json(self, messages):
        self.calls += 1
        if self._error:
            raise self._error
        if self._json_results:
            return self._json_results.pop(0)
        return []


# --- crypto -----------------------------------------------------------------

def test_crypto_roundtrip():
    ct = encrypt_key("sk-test-123", FERNET_KEY)
    assert ct != "sk-test-123"
    assert decrypt_key(ct, FERNET_KEY) == "sk-test-123"


def test_crypto_invalid_key():
    with pytest.raises(CryptoError):
        encrypt_key("sk", "not-a-valid-fernet-key")


def test_crypto_empty_inputs():
    with pytest.raises(CryptoError):
        encrypt_key("", FERNET_KEY)
    with pytest.raises(CryptoError):
        decrypt_key("", FERNET_KEY)


# --- parse_json -------------------------------------------------------------

def test_parse_json_plain():
    assert parse_json('{"a": 1}') == {"a": 1}


def test_parse_json_fence():
    assert parse_json('```json\n[1, 2]\n```') == [1, 2]


def test_parse_json_embedded():
    assert parse_json("Вот ответ: [1, 2, 3] готово") == [1, 2, 3]


def test_parse_json_invalid():
    with pytest.raises(LLMError):
        parse_json("no json here at all")


# --- LLMClient --------------------------------------------------------------

def test_client_enabled_flag():
    assert LLMClient(api_key="k").enabled
    assert not LLMClient(api_key=None).enabled


def test_client_deterministic_raises():
    client = LLMClient(api_key=None)
    with pytest.raises(LLMError):
        client.chat([{"role": "user", "content": "hi"}])


def test_client_openai_chat():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer test-key"
        body = json.loads(request.content)
        assert body["model"] == "gpt-4o-mini"
        return httpx.Response(200, json={"choices": [{"message": {"content": "hello"}}]})

    client = LLMClient(provider="openai", base_url="https://api.test/v1",
                       api_key="test-key", model="gpt-4o-mini",
                       transport=httpx.MockTransport(handler))
    assert client.chat([{"role": "user", "content": "hi"}]) == "hello"


def test_client_anthropic_chat():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["x-api-key"] == "test-key"
        body = json.loads(request.content)
        assert body["system"]  # system-сообщение вынесено отдельно
        return httpx.Response(200, json={"content": [{"type": "text", "text": "привет"}]})

    client = LLMClient(provider="anthropic", base_url="https://api.test",
                       api_key="test-key", model="claude-3",
                       transport=httpx.MockTransport(handler))
    out = client.chat([{"role": "system", "content": "sys"},
                       {"role": "user", "content": "hi"}])
    assert out == "привет"


def test_client_http_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, text="rate limited")

    client = LLMClient(api_key="k", transport=httpx.MockTransport(handler))
    with pytest.raises(LLMError):
        client.chat([{"role": "user", "content": "hi"}])


def test_client_chat_json():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": "[1,2]"}}]})

    client = LLMClient(api_key="k", transport=httpx.MockTransport(handler))
    assert client.chat_json([{"role": "user", "content": "hi"}]) == [1, 2]


# --- tasks: classify --------------------------------------------------------

def test_classify_deterministic():
    classified, skipped = classify_vacancies([{"id": "1"}], MockLLM(enabled=False))
    assert classified == [] and skipped == []


def test_classify_valid():
    client = MockLLM(json_results=[[
        {"id": "1", "req_common": "Go", "req_key": "Kafka", "req_niche": "K8s",
         "relevance": "высокая", "important": "backend", "fit_score": 8}
    ]])
    classified, skipped = classify_vacancies([{"id": "1"}], client)
    assert len(classified) == 1
    assert classified[0]["id"] == "1"
    assert classified[0]["fit_score"] == "8"
    assert classified[0]["req_key"] == "Kafka"
    assert skipped == []


def test_classify_bad_fit_skipped():
    client = MockLLM(json_results=[[{"id": "1", "fit_score": 11}]])
    classified, skipped = classify_vacancies([{"id": "1"}], client)
    assert classified == []
    assert len(skipped) == 1


def test_classify_hallucinated_id():
    client = MockLLM(json_results=[[{"id": "999", "fit_score": 5}]])
    classified, skipped = classify_vacancies([{"id": "1"}], client)
    assert classified == []
    assert any(s.get("id") == "999" for s in skipped)


def test_classify_not_list():
    client = MockLLM(json_results=[{"id": "1"}])
    classified, skipped = classify_vacancies([{"id": "1"}], client)
    assert classified == []
    assert any("не массив" in s.get("reason", "") for s in skipped)


def test_classify_llm_error():
    client = MockLLM(error=LLMError("boom"))
    classified, skipped = classify_vacancies([{"id": "1"}], client)
    assert classified == []
    assert any("LLM error" in s.get("reason", "") for s in skipped)


def test_classify_batching():
    client = MockLLM(json_results=[
        [{"id": "1", "fit_score": 5}, {"id": "2", "fit_score": 6}],
        [{"id": "3", "fit_score": 7}],
    ])
    details = [{"id": "1"}, {"id": "2"}, {"id": "3"}]
    classified, skipped = classify_vacancies(details, client, batch_size=2)
    assert len(classified) == 3
    assert client.calls == 2
    assert skipped == []


# --- tasks: cover letter / critique / summary -------------------------------

def test_cover_letter_deterministic():
    assert write_cover_letter({"id": "1"}, "ctx", MockLLM(enabled=False)) == ""


def test_cover_letter_truncated():
    client = MockLLM(text_result="x" * 2000)
    out = write_cover_letter({"id": "1"}, "ctx", client, max_chars=100)
    assert len(out) == 100


def test_cover_letter_error():
    assert write_cover_letter({"id": "1"}, "ctx", MockLLM(error=LLMError("b"))) == ""


def test_critique_deterministic():
    assert critique_resume("resume", ["req"], MockLLM(enabled=False)) == ""


def test_critique_ok():
    assert critique_resume("resume", ["req"], MockLLM(text_result="Добавьте Go")) == "Добавьте Go"


def test_summary_deterministic():
    assert summarize_requirements([{"id": "1"}], "ctx", MockLLM(enabled=False)) == ""


def test_summary_ok():
    client = MockLLM(text_result="Сводка: Go, Kafka")
    assert summarize_requirements([{"id": "1"}], "ctx", client) == "Сводка: Go, Kafka"
