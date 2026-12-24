"""LLM-клиент: OpenAI-совместимый (base_url/api_key/model) + адаптер Anthropic.

Детерминированный режим: без api_key `enabled=False`, вызовы chat/chat_json
бросают LLMError (цикл продолжает работу без LLM-классификации).

Тестируемость: принимает injectable `transport` (httpx.BaseTransport) — в тестах
используется httpx.MockTransport. Заголовок Authorization/ключ в логи не пишутся.
"""
from __future__ import annotations

import contextlib
import json
import re
from typing import Any

import httpx


class LLMError(Exception):
    """Ошибка вызова LLM (сеть, HTTP, формат ответа)."""


def parse_json(text: str) -> Any:
    """Извлечь JSON из ответа LLM (допускает markdown-ограду ```json ... ```)."""
    t = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", t, re.DOTALL)
    if m:
        t = m.group(1).strip()
    try:
        return json.loads(t)
    except json.JSONDecodeError as e:
        # Пытаемся найти первый JSON-массив/объект в тексте.
        for opener, closer in (("[", "]"), ("{", "}")):
            start = t.find(opener)
            end = t.rfind(closer)
            if start != -1 and end > start:
                try:
                    return json.loads(t[start:end + 1])
                except json.JSONDecodeError:
                    continue
        raise LLMError(f"не удалось разобрать JSON из ответа LLM: {text[:200]!r}") from e


class LLMClient:
    """OpenAI-совместимый / Anthropic клиент на httpx."""

    def __init__(
        self,
        provider: str = "openai",
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
        timeout: float = 60.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.provider = provider.lower()
        self.base_url = base_url
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self._transport = transport
        self.total_tokens = 0

    @property
    def enabled(self) -> bool:
        return bool(self.api_key)

    def _add_usage(self, data: dict[str, Any]) -> None:
        """Накопить токены из usage (OpenAI: total_tokens; Anthropic: input+output)."""
        usage = data.get("usage")
        if not isinstance(usage, dict):
            return
        total = usage.get("total_tokens")
        if total is None:
            total = (usage.get("input_tokens") or 0) + (usage.get("output_tokens") or 0)
        with contextlib.suppress(TypeError, ValueError):
            self.total_tokens += int(total or 0)

    def _request(self, url: str, headers: dict[str, str], body: dict[str, Any]) -> dict[str, Any]:
        client = httpx.Client(transport=self._transport, timeout=self.timeout)
        try:
            r = client.post(url, headers=headers, json=body)
        finally:
            client.close()
        if r.status_code != 200:
            raise LLMError(f"{self.provider} HTTP {r.status_code}: {r.text[:200]}")
        try:
            return r.json()
        except json.JSONDecodeError as e:
            raise LLMError(f"{self.provider}: не-JSON ответ: {r.text[:200]}") from e

    def chat(self, messages: list[dict[str, str]], temperature: float = 0.0,
             max_tokens: int | None = None) -> str:
        """Одиночный chat -> текст ответа."""
        if not self.enabled:
            raise LLMError("LLM не включён (нет api_key) — детерминированный режим")
        if self.provider == "anthropic":
            return self._chat_anthropic(messages, temperature, max_tokens)
        return self._chat_openai(messages, temperature, max_tokens)

    def chat_json(self, messages: list[dict[str, str]], temperature: float = 0.0,
                  max_tokens: int | None = None) -> Any:
        """Chat + разбор JSON из ответа."""
        return parse_json(self.chat(messages, temperature, max_tokens))

    def _chat_openai(self, messages: list[dict[str, str]], temperature: float,
                     max_tokens: int | None) -> str:
        url = (self.base_url or "https://api.openai.com/v1").rstrip("/") + "/chat/completions"
        headers = {"Authorization": f"Bearer {self.api_key}",
                   "Content-Type": "application/json"}
        body: dict[str, Any] = {"model": self.model, "messages": messages,
                                "temperature": temperature}
        if max_tokens:
            body["max_tokens"] = max_tokens
        data = self._request(url, headers, body)
        self._add_usage(data)
        try:
            return data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as e:
            raise LLMError(f"неожиданный формат OpenAI-ответа: {str(data)[:200]}") from e

    def _chat_anthropic(self, messages: list[dict[str, str]], temperature: float,
                        max_tokens: int | None) -> str:
        url = (self.base_url or "https://api.anthropic.com").rstrip("/") + "/v1/messages"
        headers = {"x-api-key": self.api_key or "", "anthropic-version": "2023-06-01",
                   "Content-Type": "application/json"}
        system = "\n".join(m["content"] for m in messages if m.get("role") == "system")
        msgs = [m for m in messages if m.get("role") != "system"]
        body: dict[str, Any] = {"model": self.model, "messages": msgs,
                                "temperature": temperature}
        if system:
            body["system"] = system
        if max_tokens:
            body["max_tokens"] = max_tokens
        data = self._request(url, headers, body)
        self._add_usage(data)
        try:
            return "".join(b.get("text", "") for b in data["content"])
        except (KeyError, TypeError) as e:
            raise LLMError(f"неожиданный формат Anthropic-ответа: {str(data)[:200]}") from e
