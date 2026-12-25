"""Браузерный пул (этап 4): изолированные per-user сессии + видимые sidecar'ы.

- ``BrowserPool`` — per-user Playwright-контексты на общем CDP-браузере
  (storage_state на диске).
- ``SidecarManager`` — per-user видимый браузер (Xvfb + x11vnc + Chromium +
  websockify/noVNC) для логина в hh.ru и решения капчи.
"""
from core.browser.pool import BrowserPool
from core.browser.sidecar import SidecarError, SidecarInfo, SidecarManager

__all__ = ["BrowserPool", "SidecarError", "SidecarInfo", "SidecarManager"]
