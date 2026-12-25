"""Auth-роутеры: регистрация, логин, refresh, профиль.

Пароли — argon2. Токены — JWT (access+refresh). Rate limit на IP.
"""
from __future__ import annotations

import hashlib
import logging
import secrets
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from backend.app.account_service import delete_account_data
from backend.app.billing_service import ensure_trial_subscription
from backend.app.config import get_settings
from backend.app.db import get_engine, get_session
from backend.app.deps import get_current_user
from backend.app.email_service import send_email
from backend.app.errors import ApiError
from backend.app.models import PasswordResetToken, User
from backend.app.ratelimit import rate_limit_auth
from backend.app.schemas.auth import (
    LoginRequest,
    PasswordResetConfirmRequest,
    PasswordResetRequest,
    PasswordResetResponse,
    RefreshRequest,
    RegisterRequest,
    TokenResponse,
    UserOut,
)
from backend.app.security import (
    TokenError,
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    verify_password,
)
from core.storage.sql import SqlStorage
from core.workspace import Workspace

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["auth"])


def _issue_tokens(user: User) -> TokenResponse:
    return TokenResponse(
        access_token=create_access_token(user.id, user.email, user.role),
        refresh_token=create_refresh_token(user.id),
    )


@router.post(
    "/register",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit_auth)],
)
def register(body: RegisterRequest, session: Session = Depends(get_session)) -> TokenResponse:
    existing = session.execute(select(User).where(User.email == body.email)).scalar_one_or_none()
    if existing is not None:
        raise ApiError("email_taken", "email уже зарегистрирован", status.HTTP_409_CONFLICT)
    settings = get_settings()
    user = User(
        email=body.email,
        password_hash=hash_password(body.password),
        role="developer",
        consent_at=datetime.now(UTC),
        consent_tos_version=settings.tos_version,
    )
    session.add(user)
    session.flush()
    session.refresh(user)
    # Явный коммит до выдачи токена: клиент сразу вызывает /auth/me с новым
    # токеном, а commit в teardown get_session может отстать от ответа (гонка).
    session.commit()
    # Trial-подписка при регистрации (этап 9): ядро лимитов — core/billing.
    # Тот же engine/БД, что и ORM-сессия; user уже закоммичен выше.
    storage = SqlStorage(
        Workspace(user_id=user.id, db_url=get_settings().database_url),
        engine=get_engine(),
    )
    ensure_trial_subscription(storage)
    return _issue_tokens(user)


@router.post(
    "/login",
    response_model=TokenResponse,
    dependencies=[Depends(rate_limit_auth)],
)
def login(body: LoginRequest, session: Session = Depends(get_session)) -> TokenResponse:
    user = session.execute(select(User).where(User.email == body.email)).scalar_one_or_none()
    if user is None or not verify_password(body.password, user.password_hash):
        raise ApiError("invalid_credentials", "неверный email или пароль", status.HTTP_401_UNAUTHORIZED)
    return _issue_tokens(user)


@router.post(
    "/refresh",
    response_model=TokenResponse,
    dependencies=[Depends(rate_limit_auth)],
)
def refresh(body: RefreshRequest, session: Session = Depends(get_session)) -> TokenResponse:
    try:
        payload = decode_token(body.refresh_token, "refresh")
    except TokenError as e:
        raise ApiError("invalid_refresh", str(e), status.HTTP_401_UNAUTHORIZED) from e
    try:
        user_id = int(payload["sub"])
    except (KeyError, ValueError) as e:
        raise ApiError("invalid_refresh", "некорректный токен", status.HTTP_401_UNAUTHORIZED) from e
    user = session.get(User, user_id)
    if user is None:
        raise ApiError("invalid_refresh", "пользователь не найден", status.HTTP_401_UNAUTHORIZED)
    return _issue_tokens(user)


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)) -> UserOut:
    return UserOut(
        id=user.id,
        email=user.email,
        role=user.role,
        created_at=user.created_at,
        consent_at=user.consent_at,
        consent_tos_version=user.consent_tos_version,
    )


@router.delete("/account", status_code=status.HTTP_204_NO_CONTENT)
def delete_account(
    user: User = Depends(get_current_user), session: Session = Depends(get_session)
) -> Response:
    """Удалить аккаунт и все связанные данные (152-ФЗ, ст. 21).

    Каскадно удаляет доменные таблицы по user_id (job_events — через jobs) и
    строку users. Транзакция: commit в teardown get_session, откат при ошибке.
    """
    delete_account_data(session, user.id)
    session.delete(user)
    session.flush()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _token_hash(token: str) -> str:
    """SHA-256 токена (в БД хранится хэш, не сам токен)."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@router.post(
    "/password/reset/request",
    response_model=PasswordResetResponse,
    dependencies=[Depends(rate_limit_auth)],
)
def password_reset_request(
    body: PasswordResetRequest, session: Session = Depends(get_session)
) -> PasswordResetResponse:
    """Выдать ссылку на восстановление пароля (этап 5).

    Всегда 200: не раскрывает существование email. При существующем
    пользователе — токен (TTL, одноразовый) + письмо со ссылкой; сбой SMTP не
    ломает ответ (логирование).
    """
    settings = get_settings()
    user = session.execute(
        select(User).where(User.email == body.email)
    ).scalar_one_or_none()
    if user is None:
        return PasswordResetResponse(
            message="Если email зарегистрирован, письмо со ссылкой отправлено"
        )
    # Новый запрос инвалидирует предыдущие неиспользованные токены.
    session.execute(
        delete(PasswordResetToken).where(
            PasswordResetToken.user_id == user.id,
            PasswordResetToken.used_at.is_(None),
        )
    )
    token = secrets.token_urlsafe(32)
    expires_at = datetime.now(UTC) + timedelta(minutes=settings.password_reset_ttl_minutes)
    session.add(
        PasswordResetToken(
            user_id=user.id,
            token_hash=_token_hash(token),
            expires_at=expires_at,
        )
    )
    session.commit()
    url = f"{settings.frontend_base_url}/reset-password?token={token}"
    try:
        send_email(
            settings,
            user.email,
            "JobHunter: восстановление пароля",
            "Ссылка для смены пароля (действует "
            f"{settings.password_reset_ttl_minutes} мин):\n{url}\n\n"
            "Если вы не запрашивали смену пароля — проигнорируйте письмо.",
        )
    except Exception:  # noqa: BLE001 — best-effort: сбой SMTP не ломает ответ
        logger.exception("сбой отправки письма восстановления пароля (user_id=%s)", user.id)
    return PasswordResetResponse(
        message="Если email зарегистрирован, письмо со ссылкой отправлено"
    )


@router.post(
    "/password/reset/confirm",
    response_model=PasswordResetResponse,
    dependencies=[Depends(rate_limit_auth)],
)
def password_reset_confirm(
    body: PasswordResetConfirmRequest, session: Session = Depends(get_session)
) -> PasswordResetResponse:
    """Сменить пароль по токену из письма (этап 5).

    Токен одноразовый: после успешной смены used_at фиксируется. Невалидный /
    истёкший / использованный токен — 400 invalid_token.
    """
    row = session.execute(
        select(PasswordResetToken).where(
            PasswordResetToken.token_hash == _token_hash(body.token)
        )
    ).scalar_one_or_none()
    if row is None or row.used_at is not None or row.expires_at <= datetime.now(UTC):
        raise ApiError("invalid_token", "Токен недействителен или истёк", status.HTTP_400_BAD_REQUEST)
    user = session.get(User, row.user_id)
    if user is None:
        raise ApiError("invalid_token", "Токен недействителен", status.HTTP_400_BAD_REQUEST)
    user.password_hash = hash_password(body.password)
    row.used_at = datetime.now(UTC)
    session.commit()
    return PasswordResetResponse(message="Пароль изменён")
