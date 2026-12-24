"""FastAPI-зависимости: текущий пользователь (JWT) и его storage (core).

Данные домена — только через core/storage (SqlStorage с общим engine).
Изоляция по user_id: storage привязан к id пользователя из токена.
"""
from __future__ import annotations

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from backend.app.config import get_settings
from backend.app.db import get_engine, get_session
from backend.app.errors import ApiError
from backend.app.models import User
from backend.app.security import TokenError, decode_token
from core.storage.sql import SqlStorage
from core.workspace import Workspace

_bearer = HTTPBearer(auto_error=False)


def get_current_user(
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
    session: Session = Depends(get_session),
) -> User:
    """Расшифровать access-токен и вернуть пользователя (401 при сбое)."""
    if creds is None or not creds.credentials:
        raise ApiError("unauthenticated", "нет токена", 401)
    try:
        payload = decode_token(creds.credentials, "access")
    except TokenError as e:
        raise ApiError("unauthenticated", str(e), 401) from e
    try:
        user_id = int(payload["sub"])
    except (KeyError, ValueError) as e:
        raise ApiError("unauthenticated", "некорректный токен", 401) from e
    user = session.get(User, user_id)
    if user is None:
        raise ApiError("unauthenticated", "пользователь не найден", 401)
    return user


def get_user_storage(user: User = Depends(get_current_user)) -> SqlStorage:
    """SqlStorage текущего пользователя (общий engine, изоляция по user_id)."""
    ws = Workspace(user_id=user.id, db_url=get_settings().database_url)
    return SqlStorage(ws, engine=get_engine())
