"""Браузерный пул (этап 4): изолированные сессии на пользователя, общий CDP-браузер.

Модель: один Chromium (CDP) + персистентное состояние на пользователя на
диске — ``state_dir/state_{user_id}.json`` (storage_state: cookies +
localStorage). Изоляция между юзерами гарантирована раздельными state-файлами;
персистентность — state-файлами на диске (переживают перезапуск пула).

Ключевое ограничение (проверено эмпирически): Playwright-контексты, созданные
``new_context()``, НЕ переживают отключение CDP-сессии — после ``browser.close()``
от браузера остаётся только его дефолтный контекст (профиль user-data-dir).
Поэтому пул НЕ держит долгие контексты: каждая операция открывает собственную
``connect_over_cdp``-сессию, создаёт свежий контекст, загруженный из
storage_state юзера, выполняет действие и записывает обновлённый storage_state
обратно на диск. Дефолтный контекст (legacy-пайплайн) не трогается: пул всегда
создаёт свежие контексты и никогда не использует дефолтный.

Конкурентность: per-user busy-флаг (registry) не даёт параллельным мутациям
одного юзера затереть чужое состояние; ``max_active`` ограничивает число
параллельных операций (нагрузка на браузер). Idle-юзеры (state старше
``idle_timeout``) вытесняются (state-файл удаляется). Busy старше
``busy_stale_timeout`` считается протухшим (остаток после краша) и не блокирует.
"""
from __future__ import annotations

import contextlib
import json
import os
import threading
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from core.sources.base import SourceError


class BrowserPool:
    """Пул изолированных per-user сессий на одном CDP-браузере (см. модуль)."""

    def __init__(
        self,
        cdp_url: str,
        state_dir: str | Path,
        *,
        max_active: int = 16,
        idle_timeout: float = 3600.0,
        busy_stale_timeout: float = 1800.0,
        connect_timeout: float = 10000.0,
        connect_fn: Callable[[str], Awaitable[Any]] | None = None,
    ) -> None:
        self._cdp_url = cdp_url
        self._state_dir = Path(state_dir).expanduser()
        self._state_dir.mkdir(parents=True, exist_ok=True)
        self._max_active = int(max_active)
        self._idle_timeout = float(idle_timeout)
        self._busy_stale = float(busy_stale_timeout)
        self._connect_timeout = float(connect_timeout)
        self._connect_fn = connect_fn
        self._lock = threading.Lock()
        self._evicted_total = 0
        self._errors_total = 0

    # ------------------------------------------------------------- registry
    @property
    def _registry_path(self) -> Path:
        return self._state_dir / "registry.json"

    def _read_registry(self) -> dict[str, dict]:
        try:
            data = json.loads(self._registry_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _write_registry(self, reg: dict[str, dict]) -> None:
        tmp = self._registry_path.with_name("registry.json.tmp")
        tmp.write_text(json.dumps(reg, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self._registry_path)

    def _registry_read(self) -> dict[str, dict]:
        with self._lock:
            return self._read_registry()

    def _registry_update(self, fn: Callable[[dict[str, dict]], Any]) -> None:
        with self._lock:
            reg = self._read_registry()
            fn(reg)
            self._write_registry(reg)

    @staticmethod
    def _to_uid(key: str) -> int | None:
        try:
            return int(key)
        except (TypeError, ValueError):
            return None

    def _is_busy(self, reg: dict[str, dict], uid: int) -> bool:
        """busy=True и не протух (краш-рекавери: старый busy не блокирует пул)."""
        e = reg.get(str(uid))
        if not e or not e.get("busy"):
            return False
        return (time.time() - float(e.get("busy_since", 0.0))) <= self._busy_stale

    def _active_count(self, reg: dict[str, dict]) -> int:
        return sum(1 for k in reg if self._is_busy(reg, self._to_uid(k) or -1))

    # ------------------------------------------------------------- state
    def _state_file(self, user_id: int) -> Path:
        return self._state_dir / f"state_{int(user_id)}.json"

    def _load_state(self, user_id: int) -> dict | None:
        p = self._state_file(user_id)
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except (OSError, json.JSONDecodeError):
            return None

    def _write_state_file(self, user_id: int, state: dict) -> None:
        p = self._state_file(user_id)
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, p)

    # ------------------------------------------------------------- слоты
    def _acquire_slot(self, user_id: int) -> None:
        """Занять слот: проверить лимиты и пометить юзера busy (под замком)."""
        with self._lock:
            reg = self._read_registry()
            if self._is_busy(reg, user_id):
                self._errors_total += 1
                raise SourceError(
                    f"browser pool: у юзера {user_id} уже идёт операция"
                )
            if self._active_count(reg) >= self._max_active:
                self._errors_total += 1
                raise SourceError("browser pool исчерпан: слишком много операций")
            reg[str(user_id)] = {
                "last_used": time.time(),
                "busy": True,
                "busy_since": time.time(),
            }
            self._write_registry(reg)

    def _release_slot(self, user_id: int) -> None:
        self._registry_update(
            lambda r: r.update(
                {str(user_id): {"last_used": time.time(), "busy": False, "busy_since": 0.0}}
            )
        )

    # ------------------------------------------------------------- CDP
    async def _connect(self) -> tuple[Any, Any | None]:
        """Своя CDP-сессия. Возвращает (browser, pw); pw=None, если connect_fn."""
        if self._connect_fn is not None:
            return await self._connect_fn(self._cdp_url), None
        from playwright.async_api import async_playwright

        pw = await async_playwright().start()
        try:
            browser = await pw.chromium.connect_over_cdp(
                self._cdp_url, timeout=self._connect_timeout
            )
        except Exception as exc:  # noqa: BLE001
            await pw.stop()
            raise SourceError(
                f"browser pool: не подключиться к CDP {self._cdp_url}: {exc}"
            ) from exc
        return browser, pw

    # ------------------------------------------------------------- API
    async def with_context(
        self, user_id: int, fn: Callable[[Any], Awaitable[Any]]
    ) -> Any:
        """Выполнить ``fn(ctx)`` в свежем контексте юзера (свой storage_state).

        Свежая CDP-сессия → контекст из storage_state юзера → ``fn(ctx)`` →
        обновлённый storage_state на диск → закрытие контекста и сессии.
        """
        self._acquire_slot(user_id)
        pw: Any | None = None
        try:
            browser, pw = await self._connect()
            try:
                ctx = await browser.new_context(storage_state=self._load_state(user_id))
                try:
                    result = await fn(ctx)
                finally:
                    try:
                        state = await ctx.storage_state()
                        if isinstance(state, dict):
                            self._write_state_file(user_id, state)
                    except Exception:  # noqa: BLE001 — состояние уже недоступно
                        pass
                    with contextlib.suppress(Exception):  # noqa: BLE001
                        await ctx.close()
                return result
            finally:
                with contextlib.suppress(Exception):  # noqa: BLE001
                    await browser.close()  # только отключение сессии
        finally:
            self._release_slot(user_id)
            if pw is not None:
                await pw.stop()

    def store_state(self, user_id: int, state: dict) -> None:
        """Зафиксировать пойманный storage_state (флоу «подключить hh.ru»)."""
        self._write_state_file(user_id, state)
        self._registry_update(
            lambda r: r.update(
                {str(user_id): {"last_used": time.time(), "busy": False, "busy_since": 0.0}}
            )
        )

    def load_state(self, user_id: int) -> dict | None:
        """Прочитать storage_state юзера (None, если его ещё нет)."""
        return self._load_state(user_id)

    def close_user(self, user_id: int) -> bool:
        """Удалить состояние юзера (логаут/удаление). True, если state был."""
        p = self._state_file(user_id)
        existed = p.exists()
        if existed:
            p.unlink()
        self._registry_update(lambda r: r.pop(str(user_id), None))
        return existed

    def evict_idle(self) -> list[int]:
        """Удалить state-файлы idle-юзеров (не busy, старше ``idle_timeout``)."""
        reg = self._registry_read()
        now = time.time()
        victims: list[int] = []
        for key, entry in list(reg.items()):
            uid = self._to_uid(key)
            if uid is None or self._is_busy(reg, uid):
                continue
            if (now - float(entry.get("last_used", 0.0))) > self._idle_timeout:
                victims.append(uid)
        if victims:
            for uid in victims:
                p = self._state_file(uid)
                if p.exists():
                    p.unlink()
            self._registry_update(lambda r: [r.pop(str(u), None) for u in victims])
            with self._lock:
                self._evicted_total += len(victims)
        return victims

    def stats(self) -> dict:
        reg = self._registry_read()
        uids = sorted(
            u for u in (self._to_uid(k) for k in reg) if u is not None
        )
        return {
            "active": sum(1 for u in uids if self._is_busy(reg, u)),
            "users": uids,
            "evicted_total": self._evicted_total,
            "errors_total": self._errors_total,
        }

    def health(self) -> dict:
        return {
            "cdp_url": self._cdp_url,
            "state_dir": str(self._state_dir),
            "max_active": self._max_active,
            "idle_timeout_s": self._idle_timeout,
            "evicted_total": self._evicted_total,
            "errors_total": self._errors_total,
        }
