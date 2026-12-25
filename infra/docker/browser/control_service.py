"""Control service для per-user sidecar'ов (browser-контейнер, только stdlib).

Тонкая HTTP-обёртка над ``SidecarManager`` (``sidecar.py``, копируется из
``core/browser/``): backend управляет видимыми браузерами юзеров (логин в
hh.ru, решение капчи) по localhost (host-сеть).

Эндпоинты:
  GET    /healthz                  — health менеджера
  GET    /sidecars                 — статус (без VNC-паролей)
  POST   /sidecars/{user_id}       — старт (идемпотентно) → 201/200
  DELETE /sidecars/{user_id}       — стоп → 200/404
  GET    /sidecars/{user_id}/state — экспорт storage_state → 200/404
  POST   /sidecars/{user_id}/state — инъекция storage_state → 200/404

Безопасность: bind на 127.0.0.1 (host-сеть); при заданном ``--token``
обязателен заголовок ``X-Control-Token``. Сессии защищены per-user
VNC-паролем (не передаётся в URL).
"""
from __future__ import annotations

import argparse
import asyncio
import atexit
import json
import logging
import signal
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import sidecar  # noqa: E402

log = logging.getLogger("sidecar-control")


class _Handler(BaseHTTPRequestHandler):
    server_version = "hh-sidecar-control/1"
    mgr: sidecar.SidecarManager
    token: str | None

    # ------------------------------------------------------------- utils
    def _send(self, code: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _auth_ok(self) -> bool:
        if not self.token:
            return True
        return self.headers.get("X-Control-Token") == self.token

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        data = json.loads(raw.decode("utf-8") or "{}")
        if not isinstance(data, dict):
            raise ValueError("ожидается JSON-объект")
        return data

    @staticmethod
    def _parse_user_id(path: str) -> tuple[str, int] | None:
        """/sidecars/{uid}[/state] → (suffix, uid); иначе None."""
        parts = [p for p in path.split("/") if p]
        if len(parts) < 2 or parts[0] != "sidecars":
            return None
        try:
            uid = int(parts[1])
        except ValueError:
            return None
        if uid <= 0:
            return None
        return "/".join(parts[2:]), uid

    def _sidecar_error_code(self, exc: sidecar.SidecarError) -> int:
        msg = str(exc)
        if "нет запущенного sidecar" in msg:
            return 404
        if "лимит" in msg:
            return 503
        return 500

    # ------------------------------------------------------------- routes
    def do_GET(self) -> None:
        if not self._auth_ok():
            self._send(401, {"error": "unauthorized"})
            return
        path = self.path.split("?", 1)[0]
        try:
            if path == "/healthz":
                self._send(200, self.mgr.health())
                return
            if path == "/sidecars":
                self._send(200, self.mgr.status())
                return
            parsed = self._parse_user_id(path)
            if parsed is None or parsed[0] != "state":
                self._send(404, {"error": "not found"})
                return
            _, uid = parsed
            state = asyncio.run(self.mgr.export_state(uid))
            self._send(200, state)
        except sidecar.SidecarError as exc:
            self._send(self._sidecar_error_code(exc), {"error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            log.exception("GET %s failed", path)
            self._send(500, {"error": f"internal error: {exc}"})

    def do_POST(self) -> None:
        if not self._auth_ok():
            self._send(401, {"error": "unauthorized"})
            return
        path = self.path.split("?", 1)[0]
        try:
            parsed = self._parse_user_id(path)
            if parsed is None:
                self._send(404, {"error": "not found"})
                return
            suffix, uid = parsed
            if suffix == "":
                info = self.mgr.start(uid)
                self._send(201, info.__dict__)
                return
            if suffix == "state":
                state = self._read_json()
                asyncio.run(self.mgr.inject_state(uid, state))
                self._send(200, {"injected": True})
                return
            self._send(404, {"error": "not found"})
        except sidecar.SidecarError as exc:
            self._send(self._sidecar_error_code(exc), {"error": str(exc)})
        except (ValueError, json.JSONDecodeError) as exc:
            self._send(400, {"error": f"bad request: {exc}"})
        except Exception as exc:  # noqa: BLE001
            log.exception("POST %s failed", path)
            self._send(500, {"error": f"internal error: {exc}"})

    def do_DELETE(self) -> None:
        if not self._auth_ok():
            self._send(401, {"error": "unauthorized"})
            return
        path = self.path.split("?", 1)[0]
        try:
            parsed = self._parse_user_id(path)
            if parsed is None or parsed[0] != "":
                self._send(404, {"error": "not found"})
                return
            _, uid = parsed
            stopped = self.mgr.stop(uid)
            code = 200 if stopped else 404
            self._send(code, {"stopped": stopped})
        except Exception as exc:  # noqa: BLE001
            log.exception("DELETE %s failed", path)
            self._send(500, {"error": f"internal error: {exc}"})

    def log_message(self, fmt: str, *args: Any) -> None:
        log.info("%s %s", self.address_string(), fmt % args)


def main() -> int:
    ap = argparse.ArgumentParser(description="Sidecar control service")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=9230)
    ap.add_argument("--base-dir", required=True, help="профили sidecar (user_N)")
    ap.add_argument("--chromium", required=True, help="путь к chromium")
    ap.add_argument("--novnc-static", default="/usr/share/novnc")
    ap.add_argument("--novnc-host", default="127.0.0.1")
    ap.add_argument("--max-sidecars", type=int, default=4)
    ap.add_argument("--token", default=None, help="X-Control-Token (опционально)")
    args = ap.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    mgr = sidecar.SidecarManager(
        base_dir=args.base_dir,
        chromium_bin=args.chromium,
        novnc_static=args.novnc_static,
        novnc_host=args.novnc_host,
        max_sidecars=args.max_sidecars,
    )
    _Handler.mgr = mgr
    _Handler.token = args.token

    def shutdown() -> None:
        log.info("shutdown: останавливаю sidecar'ы")
        mgr.close_all()

    atexit.register(shutdown)

    def _term_handler(signum: int, frame: Any) -> None:
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, _term_handler)

    httpd = ThreadingHTTPServer((args.host, args.port), _Handler)
    log.info(
        "sidecar control: %s:%d (base_dir=%s, max=%d)",
        args.host, args.port, args.base_dir, args.max_sidecars,
    )
    try:
        httpd.serve_forever()
    except (KeyboardInterrupt, SystemExit):
        pass
    finally:
        shutdown()
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
