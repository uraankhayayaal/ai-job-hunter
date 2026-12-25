"""Per-user sidecar (этап 4): изолированный видимый браузер на пользователя.

Модель: на пользователя — отдельная группа процессов в browser-контейнере:
  Xvfb ``:N`` (свой display) + x11vnc (VNC-сервер, per-user пароль, localhost) +
  Chromium (видимый на ``:N``, свой CDP-порт, свежий user-data-dir) +
  websockify (websocket→x11vnc, раздаёт noVNC-статистику через ``--web``).

Юзер смотрит свой экран через noVNC (в ЛК) и логинится в hh.ru / решает капчу.
Состояние (cookies) извлекается из sidecar-Chromium через CDP (``export_state``)
и сохраняется в пул (``BrowserPool.store_state``); для капчи текущий
storage_state юзера вливается в sidecar (``inject_state``), чтобы капча решалась
в той же сессии (те же cookies + тот же IP хоста).

Изоляция: у каждого sidecar свой display + свой Chromium + свой VNC-пароль;
одновременно не более ``max_sidecars`` (RAM). Управление процессами — через
инжектируемый spawner (в продакшене ``subprocess``, в тестах — фейк); CDP-
операции — через инжектируемый ``connect_fn`` (в продакшене Playwright).

Модуль самодостаточен (только stdlib): его копируют в browser-контейнер, где
нет пакета ``core`` (control service оборачивает SidecarManager в HTTP).
"""
from __future__ import annotations

import contextlib
import os
import secrets
import signal
import string
import subprocess
import threading
import time
import urllib.request
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

__all__ = ["SidecarError", "SidecarInfo", "SidecarManager"]


class SidecarError(Exception):
    """Ошибка управления sidecar (лимиты, отсутствие, сбой процессов/CDP)."""


class ProcessHandle(Protocol):
    """Интерфейс процесса (совместим с ``subprocess.Popen``)."""

    pid: int

    def poll(self) -> int | None: ...

    def wait(self, timeout: float | None = None) -> int | None: ...

    def terminate(self) -> None: ...

    def kill(self) -> None: ...


@dataclass
class SidecarInfo:
    """Публичное описание запущенного sidecar (без пароля в status())."""

    user_id: int
    display: int
    vnc_port: int
    cdp_port: int
    ws_port: int
    vnc_password: str
    novnc_url: str
    profile_dir: str
    started_at: float = field(default_factory=time.time)


@dataclass
class _Running:
    info: SidecarInfo
    procs: list[ProcessHandle]
    slot: int


Spawner = Callable[..., ProcessHandle]
ProbeFn = Callable[[str], bool]
ConnectFn = Callable[[str], Awaitable[Any]]


def _default_spawner(cmd: list[str], *, env: dict[str, str], cwd: str | None) -> Any:
    full_env = dict(os.environ)
    full_env.update(env)
    return subprocess.Popen(
        cmd,
        env=full_env,
        cwd=cwd,
        start_new_session=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _default_probe(cdp_url: str) -> bool:
    url = f"{cdp_url.rstrip('/')}/json/version"
    try:
        with urllib.request.urlopen(url, timeout=2) as r:  # noqa: S310
            return r.status == 200
    except Exception:  # noqa: BLE001 — любой сбой = ещё не готов
        return False


def _gen_password(length: int = 16) -> str:
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


class SidecarManager:
    """Менеджер per-user sidecar'ов (см. модуль). Thread-safe (lock)."""

    def __init__(
        self,
        *,
        base_dir: str | Path,
        chromium_bin: str,
        novnc_static: str = "/usr/share/novnc",
        novnc_host: str = "127.0.0.1",
        max_sidecars: int = 4,
        display_base: int = 100,
        vnc_port_base: int = 6000,
        cdp_port_base: int = 9300,
        ws_port_base: int = 9400,
        ready_timeout: float = 30.0,
        display_wait: float = 1.0,
        spawner: Spawner | None = None,
        probe_fn: ProbeFn | None = None,
        connect_fn: ConnectFn | None = None,
    ) -> None:
        self._base_dir = Path(base_dir).expanduser()
        self._base_dir.mkdir(parents=True, exist_ok=True)
        self._chromium_bin = chromium_bin
        self._novnc_static = novnc_static
        self._novnc_host = novnc_host
        self._max_sidecars = int(max_sidecars)
        self._display_base = int(display_base)
        self._vnc_port_base = int(vnc_port_base)
        self._cdp_port_base = int(cdp_port_base)
        self._ws_port_base = int(ws_port_base)
        self._ready_timeout = float(ready_timeout)
        self._display_wait = float(display_wait)
        self._spawner = spawner or _default_spawner
        self._probe_fn = probe_fn or _default_probe
        self._connect_fn = connect_fn
        self._lock = threading.Lock()
        self._sidecars: dict[int, _Running] = {}
        self._errors_total = 0

    # ------------------------------------------------------------- слоты
    def _alloc_slot(self) -> int:
        """Свободный слот ``0..max-1`` (порты/дисплей от него). Под замком."""
        with self._lock:
            used = {r.slot for r in self._sidecars.values()}
            for idx in range(self._max_sidecars):
                if idx not in used:
                    return idx
            self._errors_total += 1
            raise SidecarError(f"sidecar: лимит {self._max_sidecars} достигнут")

    def _require(self, user_id: int) -> _Running:
        with self._lock:
            running = self._sidecars.get(int(user_id))
        if running is None:
            self._errors_total += 1
            raise SidecarError(f"sidecar: у юзера {user_id} нет запущенного sidecar")
        return running

    # ------------------------------------------------------------- процессы
    def _spawn(self, cmd: list[str], env: dict[str, str]) -> ProcessHandle:
        return self._spawner(cmd, env=env, cwd=None)

    def _make_vnc_password(self, password: str, path: Path) -> None:
        handle = self._spawner(
            ["x11vnc", "-storepasswd", password, str(path)], env={}, cwd=None
        )
        rc = handle.wait(timeout=15)
        if rc != 0:
            raise SidecarError(f"sidecar: x11vnc -storepasswd завершился с кодом {rc}")

    @staticmethod
    def _kill_one(p: ProcessHandle) -> None:
        try:
            os.killpg(p.pid, signal.SIGTERM)  # pid == pgid (start_new_session)
        except (ProcessLookupError, PermissionError, OSError):
            with contextlib.suppress(Exception):  # noqa: BLE001
                p.terminate()
        deadline = time.time() + 3.0
        while time.time() < deadline:
            if p.poll() is not None:
                break
            time.sleep(0.05)
        if p.poll() is None:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                with contextlib.suppress(Exception):  # noqa: BLE001
                    p.kill()

    def _kill_procs(self, procs: list[ProcessHandle]) -> None:
        for p in reversed(procs):
            self._kill_one(p)

    def _wait_display(self) -> None:
        if self._display_wait > 0:
            time.sleep(self._display_wait)

    def _wait_ready(self, cdp_url: str) -> None:
        """Best-effort: ждём CDP до ``ready_timeout``; не бросаем (может появиться)."""
        deadline = time.time() + self._ready_timeout
        while time.time() < deadline:
            if self._probe_fn(cdp_url):
                return
            time.sleep(0.2)

    # ------------------------------------------------------------- API
    def start(self, user_id: int) -> SidecarInfo:
        """Запустить sidecar юзера (идемпотентно: если уже есть — вернуть его)."""
        uid = int(user_id)
        with self._lock:
            existing = self._sidecars.get(uid)
        if existing is not None:
            return existing.info

        idx = self._alloc_slot()
        display = self._display_base + idx
        vnc_port = self._vnc_port_base + idx
        cdp_port = self._cdp_port_base + idx
        ws_port = self._ws_port_base + idx
        profile_dir = self._base_dir / f"user_{uid}"
        profile_dir.mkdir(parents=True, exist_ok=True)
        passwd_file = profile_dir / "vnc.passwd"
        password = _gen_password()

        procs: list[ProcessHandle] = []
        try:
            self._make_vnc_password(password, passwd_file)
            procs.append(
                self._spawn(
                    [
                        "Xvfb", f":{display}", "-screen", "0",
                        "1280x800x24", "-nolisten", "tcp",
                    ],
                    env={},
                )
            )
            self._wait_display()
            procs.append(
                self._spawn(
                    [
                        "x11vnc", "-display", f":{display}", "-localhost",
                        "-rfbport", str(vnc_port), "-rfbauth", str(passwd_file),
                        "-forever", "-shared", "-noxdamage",
                    ],
                    env={},
                )
            )
            procs.append(
                self._spawn(
                    [
                        self._chromium_bin,
                        f"--remote-debugging-port={cdp_port}",
                        f"--user-data-dir={profile_dir}",
                        "--no-first-run", "--no-default-browser-check",
                        "--no-sandbox", "--disable-dev-shm-usage",
                        "--window-size=1280,800",
                        "about:blank",
                    ],
                    env={"DISPLAY": f":{display}"},
                )
            )
            procs.append(
                self._spawn(
                    [
                        "websockify", "--web", self._novnc_static,
                        str(ws_port), f"127.0.0.1:{vnc_port}",
                    ],
                    env={},
                )
            )
        except Exception:
            self._kill_procs(procs)
            raise

        info = SidecarInfo(
            user_id=uid,
            display=display,
            vnc_port=vnc_port,
            cdp_port=cdp_port,
            ws_port=ws_port,
            vnc_password=password,
            novnc_url=(
                f"http://{self._novnc_host}:{ws_port}/vnc.html"
                "?autoconnect=true&resize=scale&reconnect=true"
            ),
            profile_dir=str(profile_dir),
        )
        with self._lock:
            self._sidecars[uid] = _Running(info=info, procs=procs, slot=idx)
        self._wait_ready(f"http://127.0.0.1:{cdp_port}")
        return info

    def stop(self, user_id: int) -> bool:
        """Остановить sidecar юзера. True, если он был запущен."""
        uid = int(user_id)
        with self._lock:
            running = self._sidecars.pop(uid, None)
        if running is None:
            return False
        self._kill_procs(running.procs)
        return True

    def close_all(self) -> int:
        """Остановить все sidecar (shutdown control service). Число остановленных."""
        with self._lock:
            uids = list(self._sidecars.keys())
        for uid in uids:
            self.stop(uid)
        return len(uids)

    def status(self) -> dict:
        """Активные sidecar (без VNC-паролей)."""
        with self._lock:
            items = [r.info for r in self._sidecars.values()]
        return {
            "active": len(items),
            "max": self._max_sidecars,
            "sidecars": [
                {
                    "user_id": i.user_id,
                    "display": i.display,
                    "vnc_port": i.vnc_port,
                    "cdp_port": i.cdp_port,
                    "ws_port": i.ws_port,
                    "novnc_url": i.novnc_url,
                    "started_at": i.started_at,
                }
                for i in items
            ],
            "errors_total": self._errors_total,
        }

    def health(self) -> dict:
        return {
            "base_dir": str(self._base_dir),
            "chromium_bin": self._chromium_bin,
            "novnc_static": self._novnc_static,
            "novnc_host": self._novnc_host,
            "max_sidecars": self._max_sidecars,
            "active": self.status()["active"],
            "errors_total": self._errors_total,
        }

    def novnc_url(self, user_id: int) -> str:
        return self._require(user_id).info.novnc_url

    def vnc_password(self, user_id: int) -> str:
        return self._require(user_id).info.vnc_password

    # ------------------------------------------------------------- CDP
    async def _connect(self, cdp_url: str) -> tuple[Any, Any | None]:
        """Своя CDP-сессия к sidecar-Chromium. Возвращает (browser, pw)."""
        if self._connect_fn is not None:
            return await self._connect_fn(cdp_url), None
        from playwright.async_api import async_playwright

        pw = await async_playwright().start()
        try:
            browser = await pw.chromium.connect_over_cdp(cdp_url, timeout=10000)
        except Exception as exc:  # noqa: BLE001
            await pw.stop()
            raise SidecarError(
                f"sidecar: не подключиться к CDP {cdp_url}: {exc}"
            ) from exc
        return browser, pw

    async def export_state(self, user_id: int) -> dict:
        """Извлечь storage_state (cookies) из sidecar-Chromium через CDP."""
        running = self._require(user_id)
        cdp_url = f"http://127.0.0.1:{running.info.cdp_port}"
        browser, pw = await self._connect(cdp_url)
        try:
            if not browser.contexts:
                raise SidecarError("sidecar: нет контекста для извлечения состояния")
            ctx = browser.contexts[0]
            state = await ctx.storage_state()
            return state if isinstance(state, dict) else {}
        finally:
            with contextlib.suppress(Exception):  # noqa: BLE001
                await browser.close()
            if pw is not None:
                await pw.stop()

    async def inject_state(self, user_id: int, state: dict) -> None:
        """Влить cookies юзера в sidecar-Chromium (для решения капчи в сессии)."""
        running = self._require(user_id)
        cdp_url = f"http://127.0.0.1:{running.info.cdp_port}"
        browser, pw = await self._connect(cdp_url)
        try:
            if not browser.contexts:
                raise SidecarError("sidecar: нет контекста для вливания состояния")
            ctx = browser.contexts[0]
            cookies = state.get("cookies") if isinstance(state, dict) else None
            if cookies:
                await ctx.add_cookies(cookies)
        finally:
            with contextlib.suppress(Exception):  # noqa: BLE001
                await browser.close()
            if pw is not None:
                await pw.stop()
