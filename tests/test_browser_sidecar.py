"""Тесты этапа 4 (task 2): per-user sidecar (SidecarManager).

Дизайн: на юзера — группа процессов (Xvfb + x11vnc + Chromium + websockify/noVNC).
Fake spawner (инжект): управление процессами без реальных subprocess; CDP-операции
(export/inject state) — через инжект connect_fn (fake-браузер). Проверяем:
аллокация портов/дисплеев, изоляция двух юзеров, идемпотентность start, лимит
concurrent-sidecar'ов, stop/close_all, отсутствие пароля в status(), экспорт/
влив storage_state, убийство процессов при сбое старта.
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from core.browser.sidecar import SidecarError, SidecarManager

FAKE_CHROME = "/fake/chrome"
# Большие фейковые PID: os.killpg на них → ProcessLookupError (безопасный фолбэк
# на handle.terminate()), реальные процесс-группы не трогаются.
_FAKE_PID_BASE = 1 << 30


# ------------------------------------------------------------------ fakes
class FakeHandle:
    def __init__(self, pid: int) -> None:
        self.pid = pid
        self.returncode: int | None = None
        self.terminated = False
        self.killed = False

    def poll(self) -> int | None:
        return self.returncode

    def wait(self, timeout: float | None = None) -> int | None:
        return self.returncode if self.returncode is not None else 0

    def terminate(self) -> None:
        self.terminated = True
        self.returncode = -15

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9


class FakeSpawner:
    """Записывает команды; ``x11vnc -storepasswd`` создаёт dummy-файл пароля."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.handles: list[FakeHandle] = []
        self._next_pid = _FAKE_PID_BASE

    def __call__(
        self, cmd: list[str], *, env: dict[str, str], cwd: str | None
    ) -> FakeHandle:
        self.calls.append(list(cmd))
        if len(cmd) >= 4 and cmd[0] == "x11vnc" and cmd[1] == "-storepasswd":
            Path(cmd[3]).write_text("VNCAUTH1\ndummy-hash")
        h = FakeHandle(self._next_pid)
        self._next_pid += 1
        self.handles.append(h)
        return h


class FakeSidecarContext:
    def __init__(self) -> None:
        self._cookies: list[dict] = []

    async def storage_state(self) -> dict:
        return {"cookies": [dict(c) for c in self._cookies], "origins": []}

    async def add_cookies(self, cookies: list[dict]) -> None:
        self._cookies.extend(cookies)


class FakeSidecarBrowser:
    def __init__(self) -> None:
        self.contexts: list[FakeSidecarContext] = [FakeSidecarContext()]
        self.closed = False

    async def close(self) -> None:
        self.closed = True


def _mgr(
    tmp_path: Any,
    *,
    spawner: FakeSpawner | None = None,
    browser: FakeSidecarBrowser | None = None,
    **kw: Any,
) -> tuple[SidecarManager, FakeSpawner]:
    sp = spawner or FakeSpawner()
    connect = None
    if browser is not None:
        async def connect(_url: str) -> FakeSidecarBrowser:
            return browser

    mgr = SidecarManager(
        base_dir=tmp_path,
        chromium_bin=FAKE_CHROME,
        novnc_host="127.0.0.1",
        display_wait=0.0,
        ready_timeout=5.0,
        spawner=sp,
        probe_fn=lambda url: True,
        connect_fn=connect,
        **kw,
    )
    return mgr, sp


def run(coro: Any) -> Any:
    return asyncio.run(coro)


# ============================================================ start / info
def test_start_returns_info(tmp_path: Any) -> None:
    mgr, sp = _mgr(tmp_path)
    info = mgr.start(1)
    assert info.user_id == 1
    assert info.display == 100
    assert info.vnc_port == 6000
    assert info.cdp_port == 9300
    assert info.ws_port == 9400
    assert info.vnc_password  # непустой пароль
    assert info.novnc_url.startswith("http://127.0.0.1:9400/vnc.html")
    assert info.profile_dir == str(tmp_path / "user_1")
    # VNC-парольный файл создан (x11vnc -storepasswd)
    assert (tmp_path / "user_1" / "vnc.passwd").exists()
    # Запущены все 4 процесса (+ storepasswd)
    cmds = [c[0] for c in sp.calls]
    assert "Xvfb" in cmds and "x11vnc" in cmds and FAKE_CHROME in cmds
    assert any(c[0] == "websockify" for c in sp.calls)


def test_start_idempotent(tmp_path: Any) -> None:
    mgr, sp = _mgr(tmp_path)
    i1 = mgr.start(1)
    i2 = mgr.start(1)
    assert i1.ws_port == i2.ws_port  # тот же sidecar
    assert i1.vnc_password == i2.vnc_password
    # Chromium запущен один раз
    assert sum(1 for c in sp.calls if c[0] == FAKE_CHROME) == 1


def test_isolation_two_users(tmp_path: Any) -> None:
    mgr, _ = _mgr(tmp_path)
    a = mgr.start(1)
    b = mgr.start(2)
    assert (a.display, a.vnc_port, a.cdp_port, a.ws_port) != (
        b.display, b.vnc_port, b.cdp_port, b.ws_port,
    )
    assert a.display == 100 and b.display == 101
    assert a.ws_port == 9400 and b.ws_port == 9401
    assert a.vnc_password != b.vnc_password  # разные пароли


# ============================================================ лимит
def test_limit_reached(tmp_path: Any) -> None:
    mgr, _ = _mgr(tmp_path, max_sidecars=2)
    mgr.start(1)
    mgr.start(2)
    with pytest.raises(SidecarError, match="лимит"):
        mgr.start(3)
    assert mgr.status()["active"] == 2


def test_slot_freed_after_stop(tmp_path: Any) -> None:
    mgr, _ = _mgr(tmp_path, max_sidecars=1)
    mgr.start(1)
    assert mgr.stop(1) is True
    # Слот освобождён — можно запустить другого юзера
    mgr.start(2)
    assert mgr.status()["active"] == 1


# ============================================================ stop / status
def test_stop(tmp_path: Any) -> None:
    mgr, _ = _mgr(tmp_path)
    mgr.start(1)
    assert mgr.stop(1) is True
    assert mgr.stop(1) is False  # уже остановлен
    assert mgr.status()["active"] == 0


def test_close_all(tmp_path: Any) -> None:
    mgr, _ = _mgr(tmp_path)
    mgr.start(1)
    mgr.start(2)
    assert mgr.close_all() == 2
    assert mgr.status()["active"] == 0


def test_status_hides_password(tmp_path: Any) -> None:
    mgr, _ = _mgr(tmp_path)
    mgr.start(1)
    st = mgr.status()
    assert st["active"] == 1
    entry = st["sidecars"][0]
    assert "vnc_password" not in entry  # пароль не раскрывается в status
    assert entry["user_id"] == 1
    assert entry["novnc_url"].startswith("http://")


def test_novnc_url_and_password(tmp_path: Any) -> None:
    mgr, _ = _mgr(tmp_path)
    info = mgr.start(1)
    assert mgr.novnc_url(1) == info.novnc_url
    assert mgr.vnc_password(1) == info.vnc_password
    with pytest.raises(SidecarError, match="нет запущенного"):
        mgr.novnc_url(99)


# ============================================================ export/inject state
def test_export_state(tmp_path: Any) -> None:
    browser = FakeSidecarBrowser()
    # «Юзер залогинился» — cookies уже в контексте sidecar-Chromium
    browser.contexts[0]._cookies.append(
        {"name": "hh_session", "value": "abc", "domain": "hh.ru", "path": "/"}
    )
    mgr, _ = _mgr(tmp_path, browser=browser)
    mgr.start(1)
    state = run(mgr.export_state(1))
    assert state["cookies"][0]["name"] == "hh_session"
    assert state["cookies"][0]["value"] == "abc"
    assert browser.closed is True  # CDP-сессия закрыта


def test_inject_state(tmp_path: Any) -> None:
    browser = FakeSidecarBrowser()
    mgr, _ = _mgr(tmp_path, browser=browser)
    mgr.start(1)
    state = {
        "cookies": [
            {"name": "hh_session", "value": "xyz", "domain": "hh.ru", "path": "/"}
        ],
        "origins": [],
    }
    run(mgr.inject_state(1, state))
    names = {c["name"] for c in browser.contexts[0]._cookies}
    assert "hh_session" in names
    # Влитые cookies извлекаются экспортом (та же сессия — для капчи)
    exported = run(mgr.export_state(1))
    assert exported["cookies"][0]["value"] == "xyz"


def test_export_no_sidecar(tmp_path: Any) -> None:
    mgr, _ = _mgr(tmp_path, browser=FakeSidecarBrowser())
    with pytest.raises(SidecarError, match="нет запущенного"):
        run(mgr.export_state(1))


def test_inject_empty_state_noop(tmp_path: Any) -> None:
    browser = FakeSidecarBrowser()
    mgr, _ = _mgr(tmp_path, browser=browser)
    mgr.start(1)
    run(mgr.inject_state(1, {"cookies": [], "origins": []}))  # не бросает
    assert browser.contexts[0]._cookies == []


# ============================================================ сбой старта
class FailingChromiumSpawner(FakeSpawner):
    """Chromium падает при старте → уже запущенные процессы должны быть убиты."""

    def __call__(
        self, cmd: list[str], *, env: dict[str, str], cwd: str | None
    ) -> FakeHandle:
        if cmd and cmd[0] == FAKE_CHROME:
            raise RuntimeError("chromium failed to start")
        return super().__call__(cmd, env=env, cwd=cwd)


def test_kills_started_procs_on_failure(tmp_path: Any) -> None:
    sp = FailingChromiumSpawner()
    mgr, _ = _mgr(tmp_path, spawner=sp)
    with pytest.raises(RuntimeError, match="chromium failed"):
        mgr.start(1)
    # Xvfb (handles[1]) и x11vnc (handles[2]) убиты; storepasswd (handles[0]) — нет
    assert sp.handles[1].terminated is True
    assert sp.handles[2].terminated is True
    assert sp.handles[0].terminated is False
    assert mgr.status()["active"] == 0  # sidecar не зарегистрирован


# ============================================================ health
def test_health(tmp_path: Any) -> None:
    mgr, _ = _mgr(tmp_path, max_sidecars=3)
    h = mgr.health()
    assert h["max_sidecars"] == 3
    assert h["chromium_bin"] == FAKE_CHROME
    assert h["active"] == 0
    assert h["errors_total"] == 0
    mgr.start(1)
    assert mgr.health()["active"] == 1
