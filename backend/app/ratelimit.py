"""Rate limiting (fixed window, in-memory).

Один процесс api (один воркер) — in-memory достаточно. Мультиворкер (этап 9) —
перенести счётчики в Redis. Ключ — IP клиента.
"""
from __future__ import annotations

import threading
import time

from fastapi import Request, status

from backend.app.errors import ApiError


class RateLimiter:
    """Фиксированное окно: не более max_requests за window секунд на ключ."""

    def __init__(self, max_requests: int, window_seconds: float):
        self.max_requests = max_requests
        self.window = window_seconds
        self._hits: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            hits = self._hits.get(key, [])
            while hits and now - hits[0] > self.window:
                hits.pop(0)
            if len(hits) >= self.max_requests:
                self._hits[key] = hits
                return False
            hits.append(now)
            self._hits[key] = hits
            return True

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


# auth-эндпоинты: 20 запросов/мин на IP
_auth_limiter = RateLimiter(max_requests=20, window_seconds=60)

# privacy-аналитика (public): 30 событий/мин на IP — защита от спама
_analytics_limiter = RateLimiter(max_requests=30, window_seconds=60)


def reset_auth_limiter() -> None:
    """Сброс счётчиков (тесты/ротация)."""
    _auth_limiter.reset()


def reset_analytics_limiter() -> None:
    """Сброс счётчиков аналитики (тесты/ротация)."""
    _analytics_limiter.reset()


def rate_limit_auth(request: Request) -> None:
    """Зависимость для auth-роутов: 429 при превышении лимита."""
    key = request.client.host if request.client else "unknown"
    if not _auth_limiter.allow(key):
        raise ApiError(
            "rate_limited", "слишком много запросов", status.HTTP_429_TOO_MANY_REQUESTS
        )


def rate_limit_analytics(request: Request) -> None:
    """Зависимость для public-аналитики: 429 при превышении лимита."""
    key = request.client.host if request.client else "unknown"
    if not _analytics_limiter.allow(key):
        raise ApiError(
            "rate_limited", "слишком много запросов", status.HTTP_429_TOO_MANY_REQUESTS
        )
