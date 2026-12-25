"""Auth-роутеры: регистрация, логин, refresh, профиль.

Пароли — argon2. Токены — JWT (access+refresh). Rate limit на IP.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.billing_service import ensure_trial_subscription
from backend.app.config import get_settings
from backend.app.db import get_engine, get_session
from backend.app.deps import get_current_user
from backend.app.errors import ApiError
from backend.app.models import User
from backend.app.ratelimit import rate_limit_auth
from backend.app.schemas.auth import (
    LoginRequest,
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
    user = User(email=body.email, password_hash=hash_password(body.password), role="developer")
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
    return UserOut(id=user.id, email=user.email, role=user.role, created_at=user.created_at)
