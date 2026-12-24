"""Шифрование API-ключей LLM (Fernet).

Ключи шифруются Fernet-ключом (из env FERNET_KEY) и не логируются.
Чистые функции без зависимости от хранилища.
"""
from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken


class CryptoError(Exception):
    """Ошибка шифрования/дешифрования ключа."""


def make_fernet(key: str | bytes) -> Fernet:
    """Fernet из ключа (str или bytes)."""
    if isinstance(key, str):
        key = key.encode()
    try:
        return Fernet(key)
    except ValueError as e:
        raise CryptoError(f"невалидный Fernet-ключ: {e}") from e


def encrypt_key(plaintext: str, fernet_key: str | bytes) -> str:
    """Зашифровать API-ключ -> base64-строка."""
    if not plaintext:
        raise CryptoError("пустой ключ для шифрования")
    return make_fernet(fernet_key).encrypt(plaintext.encode()).decode()


def decrypt_key(ciphertext: str, fernet_key: str | bytes) -> str:
    """Расшифровать API-ключ (base64-строка -> str)."""
    if not ciphertext:
        raise CryptoError("пустой шифртекст")
    try:
        return make_fernet(fernet_key).decrypt(ciphertext.encode()).decode()
    except (InvalidToken, ValueError) as e:
        raise CryptoError(f"ошибка дешифрования: {e}") from e
