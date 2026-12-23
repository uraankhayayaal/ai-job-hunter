#!/usr/bin/env python3
"""Throwaway: живой тест CDP-архитектуры (запуск chrome :9222 + connect_over_cdp).

Запускает chromium с --remote-debugging-port=9222 и профилем ~/.pw-mcp-profile
(как будет делать hh-browser.service), подключается через connect_over_cdp,
открывает вкладку, проверяет и завершает. Не трогать hh.ru (только about:blank).
"""
import asyncio
import json
import os
import subprocess
import sys
import urllib.request

BIN = "/home/ayaal/.cache/ms-playwright/chromium-1259/chrome-linux64/chrome"
PROFILE = os.path.expanduser("~/.pw-mcp-profile")
CDP = "http://localhost:9222"


def cdp_version():
    try:
        with urllib.request.urlopen(CDP + "/json/version", timeout=2) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except Exception:
        return None


async def main():
    proc = subprocess.Popen(
        [BIN,
         "--remote-debugging-port=9222",
         "--user-data-dir=" + PROFILE,
         "--no-first-run",
         "--no-default-browser-check"],
        env={**os.environ, "DISPLAY": ":99"},
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        ver = None
        for _ in range(40):
            ver = cdp_version()
            if ver:
                break
            await asyncio.sleep(0.5)
        if not ver:
            print(json.dumps({"ok": False, "error": "CDP не поднялся за 20 c"}))
            return 1

        from playwright.async_api import async_playwright
        pw = await async_playwright().start()
        try:
            browser = await pw.chromium.connect_over_cdp(CDP, timeout=10000)
            if not browser.contexts:
                print(json.dumps({"ok": False, "error": "нет контекстов"}))
                return 1
            ctx = browser.contexts[0]
            page = await ctx.new_page()
            await page.goto("about:blank", timeout=10000)
            title = await page.title()
            n_pages = len(ctx.pages)
            await page.close()
            print(json.dumps({"ok": True, "browser": ver.get("Browser"),
                              "pages": n_pages, "title": title}))
            return 0
        finally:
            await pw.stop()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()


sys.exit(asyncio.run(main()))
