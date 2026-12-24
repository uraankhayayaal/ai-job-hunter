"""LLM-слой: клиент (OpenAI-совместимый / Anthropic), задачи, промпты, шифрование.

Детерминированный режим: без API-ключа задачи возвращают пустой результат,
цикл работает без LLM-классификации (только детерминированный триаж + топ-10).
"""
from core.llm.client import LLMClient, LLMError, parse_json
from core.llm.crypto import CryptoError, decrypt_key, encrypt_key, make_fernet
from core.llm.tasks import (
    LLM,
    classify_vacancies,
    critique_resume,
    summarize_requirements,
    write_cover_letter,
)

__all__ = [
    "LLMClient", "LLMError", "parse_json",
    "CryptoError", "encrypt_key", "decrypt_key", "make_fernet",
    "LLM", "classify_vacancies", "critique_resume",
    "summarize_requirements", "write_cover_letter",
]
