#!/usr/bin/env python3
"""Проверка доступных пакетов (разработка, одноразово)."""
import importlib
for m in ("playwright", "playwright.async_api", "httpx", "asyncio"):
    try:
        mod = importlib.import_module(m)
        print("OK  ", m, getattr(mod, "__version__", ""))
    except Exception as e:
        print("FAIL", m, type(e).__name__, str(e)[:100])
