"""Тесты этапа 4 (task 1): браузерный пул (BrowserPool) + pool-режим HHSource.

Дизайн: storage_state на операцию — каждая мутация открывает свою CDP-сессию,
создаёт свежий контекст из storage_state юзера, выполняет действие и пишет
обновлённый storage_state на диск (Playwright-контексты не переживают
отключение CDP, проверено эмпирически). Fake CDP-браузер (инжект connect_fn):
изоляция на юзера, персистентность (переживает «перезапуск» пула), busy-защита,
лимит concurrent-операций, idle-eviction, дефолтный контекст не трогается.
HHSource: _cdp_page в pool-режиме идёт через pool.with_context.
Live smoke (skipif, если нет CDP :9222): два юзера на реальном браузере.
"""
from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import httpx
import pytest

from core.browser.pool import BrowserPool
from core.sources.base import SourceError
from core.sources.hh import HHSource

CFG = {"fetch": {"timeout": 5, "delay_min": 0.0, "delay_max": 0.0, "batch_limit": 10}}
RESUMES = {"R1": {"text": "t", "title": "T", "hash": "h1"}}
NO_SLEEP = lambda s: None  # noqa: E731


# ------------------------------------------------------------------ fakes
class FakePage:
    def __init__(self, ctx: FakeContext) -> None:
        self.ctx = ctx
        self.closed = False

    async def close(self) -> None:
        self.closed = True


class FakeContext:
    def __init__(self, browser: FakeBrowser) -> None:
        self.browser = browser
        self._cookies: list[dict] = []
        self.pages: list[FakePage] = []
        self.closed = False

    async def new_page(self) -> FakePage:
        p = FakePage(self)
        self.pages.append(p)
        return p

    async def add_cookies(self, cookies: list[dict]) -> None:
        self._cookies.extend(cookies)

    async def cookies(self) -> list[dict]:
        return [dict(c) for c in self._cookies]

    async def storage_state(self) -> dict:
        return {"cookies": [dict(c) for c in self._cookies], "origins": []}

    async def close(self) -> None:
        self.closed = True
        self.browser._remove(self)


class FakeBrowser:
    """Имитация CDP-браузера: fresh-контексты изолированы, дефолтный — свой."""

    def __init__(self) -> None:
        self.contexts: list[FakeContext] = []
        self.default = FakeContext(self)  # дефолтный контекст (legacy-профиль)
        self.contexts.append(self.default)
        self.closed = False

    def _remove(self, ctx: FakeContext) -> None:
        if ctx in self.contexts:
            self.contexts.remove(ctx)

    async def new_context(self, storage_state: dict | None = None) -> FakeContext:
        ctx = FakeContext(self)
        if storage_state:
            ctx._cookies.extend(storage_state.get("cookies", []))
        self.contexts.append(ctx)
        return ctx

    async def close(self) -> None:
        self.closed = True  # только отключение сессии


def _pool(tmp_path: Any, browser: FakeBrowser, **kw: Any) -> BrowserPool:
    async def connect(_url: str) -> FakeBrowser:
        return browser

    return BrowserPool("http://fake:9222", tmp_path, connect_fn=connect, **kw)


def run(coro: Any) -> Any:
    return asyncio.run(coro)


def _set_busy(reg_path: Any, uid: int, busy: bool) -> None:
    """Симулировать busy в registry (идёт мутация / остаток после краша)."""
    reg = json.loads(reg_path.read_text()) if reg_path.exists() else {}
    reg[str(uid)] = {"last_used": time.time(), "busy": busy, "busy_since": time.time()}
    reg_path.write_text(json.dumps(reg))


# ============================================================ изоляция
def test_isolation_two_users(tmp_path: Any) -> None:
    browser = FakeBrowser()
    pool = _pool(tmp_path, browser)

    async def add_u1(ctx: Any) -> None:
        await ctx.add_cookies(
            [{"name": "session_u1", "value": "a", "domain": "hh.ru", "path": "/"}]
        )

    async def names(ctx: Any) -> set:
        return {c["name"] for c in await ctx.cookies()}

    run(pool.with_context(1, add_u1))
    run(pool.with_context(2, names))  # state юзера 2 (пустой)
    n1 = run(pool.with_context(1, names))
    n2 = run(pool.with_context(2, names))
    assert "session_u1" in n1
    assert "session_u1" not in n2


# ============================================================ персистентность
def test_state_survives_pool_restart(tmp_path: Any) -> None:
    """Ключевой критерий: состояние переживает «перезапуск» пула (storage_state)."""
    browser = FakeBrowser()
    pool1 = _pool(tmp_path, browser)

    async def add(ctx: Any) -> None:
        await ctx.add_cookies(
            [{"name": "session", "value": "abc", "domain": "hh.ru", "path": "/"}]
        )

    run(pool1.with_context(1, add))
    pool2 = _pool(tmp_path, browser)  # «перезапуск»: новый инстанс, тот же state_dir

    async def read(ctx: Any) -> str | None:
        for c in await ctx.cookies():
            if c["name"] == "session":
                return c["value"]
        return None

    assert run(pool2.with_context(1, read)) == "abc"


def test_same_user_sequential_state(tmp_path: Any) -> None:
    browser = FakeBrowser()
    pool = _pool(tmp_path, browser)

    async def add_a(ctx: Any) -> None:
        await ctx.add_cookies([{"name": "a", "value": "1", "domain": "x.com", "path": "/"}])

    async def add_b(ctx: Any) -> None:
        await ctx.add_cookies([{"name": "b", "value": "2", "domain": "x.com", "path": "/"}])

    async def names(ctx: Any) -> set:
        return {c["name"] for c in await ctx.cookies()}

    run(pool.with_context(1, add_a))
    run(pool.with_context(1, add_b))
    assert {"a", "b"} <= run(pool.with_context(1, names))


# ============================================================ busy-флаг
def test_busy_flag_during_mutation(tmp_path: Any) -> None:
    browser = FakeBrowser()
    pool = _pool(tmp_path, browser)
    reg_path = tmp_path / "registry.json"
    seen: list[bool] = []

    async def peek(_ctx: Any) -> None:
        seen.append(bool(json.loads(reg_path.read_text())["1"]["busy"]))

    run(pool.with_context(1, peek))
    assert seen == [True]  # во время мутации busy=True
    assert json.loads(reg_path.read_text())["1"]["busy"] is False


def test_same_user_already_active(tmp_path: Any) -> None:
    browser = FakeBrowser()
    pool = _pool(tmp_path, browser)
    reg_path = tmp_path / "registry.json"

    async def noop(_ctx: Any) -> None:
        return None

    run(pool.with_context(1, noop))
    _set_busy(reg_path, 1, busy=True)  # симулируем идущую операцию
    with pytest.raises(SourceError, match="уже идёт"):
        run(pool.with_context(1, noop))


# ============================================================ лимиты
def test_pool_exhausted(tmp_path: Any) -> None:
    browser = FakeBrowser()
    pool = _pool(tmp_path, browser, max_active=2)
    reg_path = tmp_path / "registry.json"

    async def noop(_ctx: Any) -> None:
        return None

    run(pool.with_context(1, noop))
    run(pool.with_context(2, noop))
    _set_busy(reg_path, 1, busy=True)
    _set_busy(reg_path, 2, busy=True)  # оба заняты → лимит достигнут

    with pytest.raises(SourceError, match="исчерпан"):
        run(pool.with_context(3, noop))
    assert 3 not in pool.stats()["users"]


# ============================================================ eviction
def test_idle_eviction(tmp_path: Any) -> None:
    browser = FakeBrowser()
    pool = _pool(tmp_path, browser, idle_timeout=0.05)

    async def noop(_ctx: Any) -> None:
        return None

    run(pool.with_context(1, noop))
    time.sleep(0.1)
    assert pool.evict_idle() == [1]
    assert not (tmp_path / "state_1.json").exists()  # state удалён
    assert pool.stats()["users"] == []
    assert pool.stats()["evicted_total"] == 1


# ============================================================ store/close
def test_store_state_login_flow(tmp_path: Any) -> None:
    browser = FakeBrowser()
    pool = _pool(tmp_path, browser)
    state = {
        "cookies": [
            {"name": "hh_session", "value": "xyz", "domain": "hh.ru", "path": "/"}
        ],
        "origins": [],
    }
    pool.store_state(5, state)
    assert (tmp_path / "state_5.json").exists()

    async def read(ctx: Any) -> str | None:
        for c in await ctx.cookies():
            if c["name"] == "hh_session":
                return c["value"]
        return None

    assert run(pool.with_context(5, read)) == "xyz"


def test_close_user(tmp_path: Any) -> None:
    browser = FakeBrowser()
    pool = _pool(tmp_path, browser)

    async def add(ctx: Any) -> None:
        await ctx.add_cookies([{"name": "s", "value": "1", "domain": "x.com", "path": "/"}])

    run(pool.with_context(1, add))
    assert pool.close_user(1) is True
    assert not (tmp_path / "state_1.json").exists()
    assert pool.close_user(1) is False  # уже удалено


# ============================================================ дефолтный контекст
def test_default_context_untouched(tmp_path: Any) -> None:
    browser = FakeBrowser()
    pool = _pool(tmp_path, browser)

    async def noop(_ctx: Any) -> None:
        return None

    run(pool.with_context(1, noop))
    assert browser.default in browser.contexts  # legacy-профиль не тронут
    assert browser.default.closed is False
    assert run(browser.default.cookies()) == []  # cookies юзеров туда не попали


# ============================================================ health/stats
def test_health_and_stats(tmp_path: Any) -> None:
    browser = FakeBrowser()
    pool = _pool(tmp_path, browser, max_active=8, idle_timeout=123.0)
    h = pool.health()
    assert h["max_active"] == 8
    assert h["idle_timeout_s"] == 123.0
    assert h["cdp_url"] == "http://fake:9222"
    assert h["evicted_total"] == 0
    assert h["errors_total"] == 0
    st = pool.stats()
    assert st["active"] == 0
    assert st["users"] == []


# ============================================================ HHSource pool-режим
class _FakePool:
    def __init__(self, browser: FakeBrowser) -> None:
        self._browser = browser
        self.calls: list[int] = []
        self.last_ctx: FakeContext | None = None

    async def with_context(self, user_id: int, fn: Any) -> Any:
        self.calls.append(user_id)
        self.last_ctx = await self._browser.new_context()
        return await fn(self.last_ctx)


def test_hh_pooled_mode_uses_pool() -> None:
    browser = FakeBrowser()
    pool = _FakePool(browser)
    src = HHSource(
        config=CFG, resumes=RESUMES, cdp_url="http://fake:9222",
        sleep_fn=NO_SLEEP, pool=pool, user_id=7,
    )
    captured: dict[str, Any] = {}

    async def action(page: Any) -> dict:
        captured["page"] = page
        return {"ok": True}

    assert src._cdp_page(action) == {"ok": True}
    assert pool.calls == [7]
    assert captured["page"].ctx is pool.last_ctx  # вкладка из контекста пула
    assert captured["page"].closed is True


def test_hh_pooled_no_user_id() -> None:
    pool = _FakePool(FakeBrowser())
    src = HHSource(
        config=CFG, resumes=RESUMES, cdp_url="http://fake:9222",
        sleep_fn=NO_SLEEP, pool=pool, user_id=None,
    )

    async def action(_page: Any) -> dict:
        return {}

    with pytest.raises(SourceError, match="user_id"):
        src._cdp_page(action)


# ============================================================ live smoke
def _cdp_reachable(url: str = "http://127.0.0.1:9222", timeout: float = 3.0) -> bool:
    try:
        with httpx.Client(timeout=timeout) as client:
            r = client.get(f"{url}/json/version")
            return r.status_code == 200
    except Exception:  # noqa: BLE001
        return False


LIVE_CDP = _cdp_reachable()


def _make_add(name: str) -> Any:
    async def fn(ctx: Any) -> None:
        await ctx.add_cookies(
            [{"name": name, "value": "v", "domain": "example.com", "path": "/"}]
        )

    return fn


async def _names(ctx: Any) -> set:
    return {c["name"] for c in await ctx.cookies()}


@pytest.mark.skipif(not LIVE_CDP, reason="нет живого CDP-браузера на :9222")
def test_live_two_users_isolation(tmp_path: Any) -> None:
    pool = BrowserPool("http://127.0.0.1:9222", tmp_path)
    try:
        asyncio.run(pool.with_context(9001, _make_add("smoke_u1")))
        asyncio.run(pool.with_context(9002, _make_add("smoke_u2")))
        n1 = asyncio.run(pool.with_context(9001, _names))
        n2 = asyncio.run(pool.with_context(9002, _names))
        assert "smoke_u1" in n1 and "smoke_u2" not in n1
        assert "smoke_u2" in n2 and "smoke_u1" not in n2
        assert pool.stats()["active"] == 0
    finally:
        pool.close_user(9001)
        pool.close_user(9002)
