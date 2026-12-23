#!/usr/bin/env python3
"""Проба api.hh.ru через httpx (разработка, одноразово)."""
try:
    import httpx
except ImportError as e:
    print("httpx не установлен:", e)
    raise SystemExit(1)

print("httpx", httpx.__version__)
UA = "hh-pipeline/1.0 (ayaal@example.com)"
URL = "https://api.hh.ru/vacancies/140981043"

for label, kwargs in [
    ("http1", {"http2": False}),
    ("http2", {"http2": True}),
]:
    try:
        with httpx.Client(headers={"User-Agent": UA}, timeout=25, **kwargs) as c:
            r = c.get(URL)
            print(label, "->", r.status_code, r.text[:100].replace("\n", " "))
    except Exception as e:
        print(label, "->", type(e).__name__, str(e)[:150])
