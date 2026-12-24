"""Безопасность: хеширование паролей (argon2) и JWT (access/refresh).

Пароли — argon2-cffi. Токены — pyjwt (HS256). Access — короткий TTL,
refresh — длинный (с jti для возможной ротации/ревокации).
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error

from backend.app.config import get_settings

_ph = PasswordHasher()


class TokenError(Exception):
    """Недействительный/просроченный/неверного типа токен."""


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _ph.verify(password_hash, password)
    except Argon2Error:
        return False


def _utcnow() -> datetime:
    return datetime.now(UTC)


def create_access_token(user_id: int, email: str, role: str) -> str:
    s = get_settings()
    now = _utcnow()
    payload = {
        "sub": str(user_id),
        "email": email,
        "role": role,
        "type": "access",
        "iat": now,
        "exp": now + timedelta(minutes=s.access_token_ttl_minutes),
    }
    return jwt.encode(payload, s.jwt_secret, algorithm=s.jwt_algorithm)


def create_refresh_token(user_id: int) -> str:
    s = get_settings()
    now = _utcnow()
    payload = {
        "sub": str(user_id),
        "type": "refresh",
        "jti": uuid.uuid4().hex,
        "iat": now,
        "exp": now + timedelta(days=s.refresh_token_ttl_days),
    }
    return jwt.encode(payload, s.jwt_secret, algorithm=s.jwt_algorithm)


def decode_token(token: str, expected_type: str) -> dict:
    """Расшифровать JWT и проверить тип. Бросает TokenError при любом сбое."""
    s = get_settings()
    try:
        payload = jwt.decode(token, s.jwt_secret, algorithms=[s.jwt_algorithm])
    except jwt.PyJWTError as e:
        raise TokenError(f"недействительный токен: {e}") from e
    if not isinstance(payload, dict) or payload.get("type") != expected_type:
        raise TokenError("неверный тип токена")
    return payload
