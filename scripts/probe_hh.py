#!/usr/bin/env python3
"""Диагностика: отдаёт ли hh.ru контент по обычному HTTP (без браузера).

Проверяет: сетевой доступ, статус, размер HTML, маркеры (капча, __NEXT_DATA__,
SSR-контент вакансии), заголовки ответа. Используется перед прогоном fetch_hh.py
и при диагностике окружения (скилл hh-infra).

ВАЖНО: поиск по resume_hash требует залогиненной сессии — без cookies hh.ru
отдаёт общий поиск (страница «Найдено N вакансий» без фильтра по резюме).
Детальные страницы вакансий (hh.ru/vacancy/{id}) работают БЕЗ авторизации.

Запуск:
  python3 scripts/probe_hh.py [URL]          # проба страницы (по умолчанию вакансия из CSV)
  python3 scripts/probe_hh.py --search       # страница поиска по R1 (без сессии — общий)
  python3 scripts/probe_hh.py URL --text     # выдать текст страницы (строки, как innerText)
  python3 scripts/probe_hh.py URL --around "маркер" [N]  # строки вокруг маркера
"""
import json
import os
import re
import sys
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hh_text import CAPTCHA_MARK, html_to_lines

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UA_LIST = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36",
]


def pick_vacancy_url():
    """Первый URL вакансии из data/vacancies.csv (для живого проба)."""
    p = os.path.join(ROOT, "data", "vacancies.csv")
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            next(f)
            for line in f:
                m = re.search(r"(https://hh\.ru/vacancy/\d+)", line)
                if m:
                    return m.group(1)
    return "https://hh.ru/vacancy/140981043"


def fetch(url, ua=None):
    req = urllib.request.Request(url, headers={
        "User-Agent": ua or UA_LIST[0],
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "ru,en;q=0.8",
    })
    with urllib.request.urlopen(req, timeout=25) as r:
        return r.status, dict(r.headers), r.read().decode("utf-8", "replace")


def analyze(url, status, headers, html):
    low = html.lower()
    title_m = re.search(r"<title>(.*?)</title>", html, re.S | re.I)
    return {
        "url": url,
        "http_status": status,
        "html_len": len(html),
        "server": headers.get("Server", ""),
        "content_type": headers.get("Content-Type", ""),
        "captcha": CAPTCHA_MARK in low,
        "has_next_data": "__NEXT_DATA__" in html,
        "title": (title_m.group(1).strip()[:120] if title_m else ""),
        "markers": {
            "сейчас смотрят": "сейчас смотрят" in low,
            "где работать": "где работать" in low or "где предстоит работать" in low,
            "требования": "требования" in low,
            "откликнуться": "откликнуться" in low,
            "ключевые навыки": "ключевые навыки" in low,
        },
    }


def parse_args(argv):
    url, mode_text, mode_around, mode_search = None, False, False, False
    around_marker, around_n = None, 8
    for a in argv:
        if a == "--text":
            mode_text = True
        elif a == "--around":
            mode_around = True
        elif a == "--search":
            mode_search = True
        elif url is None:
            url = a
        elif around_marker is None:
            around_marker = a
        elif around_n is None:
            around_n = int(a)
    return url, mode_text, mode_around, mode_search, around_marker, around_n


def main():
    url, mode_text, mode_around, mode_search, around_marker, around_n = parse_args(sys.argv[1:])

    if mode_search:
        import storage
        hashes = storage.load_resume_hashes()
        h = hashes.get("R1", "")
        url = "https://hh.ru/search/vacancy?resume_hash=%s&page=0&order=DATE" % h if h else "https://hh.ru/search/vacancy?order=DATE"
    if url is None:
        url = pick_vacancy_url()

    out = {"status": "ok"}
    try:
        status, headers, html = fetch(url)
        if mode_text or mode_around:
            lines = html_to_lines(html)
            if mode_around and around_marker:
                idx = [i for i, l in enumerate(lines) if around_marker.lower() in l.lower()]
                out["info"] = analyze(url, status, headers, html)
                out["lines"] = []
                for i in idx[:3]:
                    out["lines"].append({"at": i, "context": lines[max(0, i - 3):i + around_n]})
            else:
                out["lines"] = lines
        else:
            out["info"] = analyze(url, status, headers, html)
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode("utf-8", "replace")[:500]
        except Exception:
            pass
        out = {"status": "error", "error": "HTTP %s" % e.code,
               "body_head": body, "captcha": CAPTCHA_MARK in body.lower()}
    except Exception as e:
        out = {"status": "error", "error": "%s: %s" % (type(e).__name__, e)}
    print(json.dumps(out, ensure_ascii=False))
    sys.exit(0 if out.get("status") == "ok" else 1)


if __name__ == "__main__":
    main()
