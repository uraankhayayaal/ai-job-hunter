"""Шина событий для SSE (этап 9, инкремент 9): Redis pub/sub как сигнал пробуждения.

Источник истины — Postgres (job_events): события пишутся исполнителем джоба
(in-process раннер или Celery-воркер). Шина только сообщает SSE-обработчику,
что по джобу могли появиться новые события (nudge по job_id) — SSE перечитывает
БД. Если шина недоступна — SSE деградирует в опрос БД (как до инкремента 9),
события не теряются.

Канал: job_events, payload: {"job_id": N}.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from typing import Any, Protocol

from backend.app.config import Settings

logger = logging.getLogger(__name__)

CHANNEL = "job_events"


class EventSubscription(Protocol):
    """Подписка SSE-обработчика на nudges."""

    async def start(self) -> None:
        """Активировать подписку (подключение к шине)."""
        ...

    async def wait(self, job_id: int, timeout: float) -> bool:
        """Дождаться nudge по job_id; True — получен, False — таймаут."""
        ...

    async def close(self) -> None:
        """Закрыть подписку (освободить соединение)."""
        ...


class EventBus(Protocol):
    """Шина событий: publish — nudge, subscribe — подписка для SSE."""

    def publish(self, job_id: int) -> None:
        ...

    def subscribe(self) -> EventSubscription:
        ...


class NullBus:
    """Без шины (runner_mode=process): publish — no-op, wait — всегда таймаут.

    SSE при NullBus опрашивает БД с периодом _POLL_SECONDS — поведение
    идентично доинкрементному.
    """

    def publish(self, job_id: int) -> None:
        return None

    def subscribe(self) -> EventSubscription:
        return _NullSubscription()


class _NullSubscription:
    async def start(self) -> None:
        return None

    async def wait(self, job_id: int, timeout: float) -> bool:
        await asyncio.sleep(timeout)
        return False

    async def close(self) -> None:
        return None


class RedisEventBus:
    """Redis pub/sub: publish — nudge {job_id}, subscribe — очередь сообщений.

    publish — sync (redis-py), вызывается из исполнителя джоба; subscribe —
    async (redis.asyncio), вызывается из SSE-генератора.
    """

    def __init__(self, url: str):
        import redis

        self._url = url
        # таймауты: сбой Redis не должен блокировать исполнителя джоба
        self._pub = redis.Redis.from_url(url, socket_connect_timeout=3, socket_timeout=3)

    def publish(self, job_id: int) -> None:
        self._pub.publish(CHANNEL, json.dumps({"job_id": job_id}))

    def subscribe(self) -> EventSubscription:
        return _RedisSubscription(self._url)


class _RedisSubscription:
    """Фоновый task читает pubsub.listen() и кладёт сообщения в asyncio.Queue."""

    def __init__(self, url: str):
        self._url = url
        self._queue: asyncio.Queue[bytes] = asyncio.Queue()
        self._redis: Any = None
        self._pubsub: Any = None
        self._task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        import redis.asyncio as aioredis

        # только socket_connect_timeout: ограничивает время подключения при
        # сбое Redis; socket_timeout НЕ ставим — он прервал бы длинный
        # pubsub.listen() (таймаут чтения без сообщений).
        self._redis = aioredis.Redis.from_url(
            self._url, socket_connect_timeout=3
        )
        self._pubsub = self._redis.pubsub()
        await self._pubsub.subscribe(CHANNEL)
        self._task = asyncio.create_task(self._pump())

    async def _pump(self) -> None:
        assert self._pubsub is not None
        try:
            async for message in self._pubsub.listen():
                if message.get("type") == "message":
                    data = message.get("data")
                    if data is not None:
                        await self._queue.put(data)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — потеря подписки не роняет SSE
            logger.warning(
                "SSE: подписка на Redis потеряна — фолбэк в опрос БД", exc_info=True
            )

    async def wait(self, job_id: int, timeout: float) -> bool:
        while True:
            try:
                raw = await asyncio.wait_for(self._queue.get(), timeout=timeout)
            except TimeoutError:
                return False
            try:
                payload = json.loads(raw)
            except (TypeError, ValueError):
                continue
            if isinstance(payload, dict) and payload.get("job_id") == job_id:
                return True

    async def close(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        if self._pubsub is not None:
            try:
                await self._pubsub.unsubscribe()
                await self._pubsub.aclose()
            except Exception:  # noqa: BLE001 — закрытие не критично
                pass
            self._pubsub = None
        if self._redis is not None:
            with contextlib.suppress(Exception):  # noqa: BLE001 — закрытие не критично
                await self._redis.aclose()
            self._redis = None


def build_events_bus(settings: Settings) -> EventBus:
    """Celery-режим — Redis pub/sub (воркер и API в разных процессах);
    иначе — NullBus (опрос БД)."""
    if settings.runner_mode == "celery":
        return RedisEventBus(settings.redis_url)
    return NullBus()
