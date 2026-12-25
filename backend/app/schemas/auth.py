"""Схемы auth: регистрация, логин, refresh, профиль."""
from __future__ import annotations

import re
from datetime import datetime

from pydantic import BaseModel, Field, field_validator, model_validator

_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")


def _validate_email(v: str) -> str:
    v = v.strip().lower()
    if not v or len(v) > 320 or not _EMAIL_RE.match(v):
        raise ValueError("некорректный email")
    return v


class RegisterRequest(BaseModel):
    email: str
    password: str = Field(min_length=8, max_length=128)
    # Согласие на обработку ПДн (152-ФЗ). По умолчанию True: по ToS §3
    # регистрация сама по себе является согласием; фронтенд присылает явное
    # значение чекбокса. Явный consent=false отклоняется (нет согласия).
    consent: bool = True

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        return _validate_email(v)

    @model_validator(mode="after")
    def _check_consent(self) -> RegisterRequest:
        if not self.consent:
            raise ValueError("нужно согласие на обработку персональных данных")
        return self


class LoginRequest(BaseModel):
    email: str
    password: str

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        return _validate_email(v)


class RefreshRequest(BaseModel):
    refresh_token: str


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class UserOut(BaseModel):
    id: int
    email: str
    role: str
    created_at: datetime
    consent_at: datetime | None = None
    consent_tos_version: str | None = None


class PasswordResetRequest(BaseModel):
    """Запрос ссылки на восстановление пароля (email)."""

    email: str

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        return _validate_email(v)


class PasswordResetConfirmRequest(BaseModel):
    """Подтверждение: токен из письма + новый пароль."""

    token: str = Field(min_length=16, max_length=128)
    password: str = Field(min_length=8, max_length=128)


class PasswordResetResponse(BaseModel):
    message: str
