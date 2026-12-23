#!/usr/bin/env python3
"""Автономный сбор деталей вакансий hh.ru по обычному HTTP (без браузера).

Ключевые факты (проверено пробами, см. probe_hh.py):
  - страницы деталей (hh.ru/vacancy/{id}) отдаются SSR и работают БЕЗ авторизации;
  - поиск по resume_hash требует залогиненной сессии → поиск остаётся на
    Playwright MCP (extract_search.js); fetch_hh.py получает поисковые JSON
    (r{1,2}_p*.json) из .scratch/vac/, отфильтровывает уже обработанные ID
    (state.json) и детали новых по HTTP.

Поток:
  1. источник кандидатов:
     a) --queue PATH — JSON-файл (массив ID или triage_{resume}.json с
        fetch_queue; resume берётся из файла, если не задан --resume);
     b) --details ID... — явный список;
     c) иначе мерж поиска r{resume}_p*.json (порядок страниц, дедуп по id);
  2. исключение ID из state.json processed[resume] (если не --include-known)
     и компаний из «Исключённые компании» PROFILE.md (в режиме мержа поиска);
  3. по каждой странице: ротация UA, задержка delay_min..delay_max, timeout,
     одна повторная попытка при сетевой ошибке; 404/410 → закрыта;
  4. детали пишутся батчами по `batch` в {out-prefix}_{ts}_{k}.json;
     после каждого батча — mark_processed (идемпотентность при перезапуске);
  5. капча («подтвердите, что вы не робот») → сохранить скачанное, exit 2.

Запуск:
  python3 scripts/fetch_hh.py --resume R1 [--max N] [--json]
  python3 scripts/fetch_hh.py --queue .scratch/vac/triage_r1.json --json
  python3 scripts/fetch_hh.py --details 123 456 --resume R1   # явный список ID
  python3 scripts/fetch_hh.py --resume R1 --include-known     # пере-сбор

Коды выхода: 0 = ок; 2 = капча; 1 = ошибка (все кандидаты упали).
"""
import argparse
import datetime
import json
import os
import random
import re
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import storage
from hh_text import CAPTCHA_MARK, html_to_lines, parse_details

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SEARCH_DIR = os.path.join(ROOT, ".scratch", "vac")
UA_LIST = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36",
]
SEARCH_FILE_RE = re.compile(r"^r(\d)_p(\d+)\.json$")


def http_get(url, timeout, ua_index):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA_LIST[ua_index % len(UA_LIST)],
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "ru,en;q=0.8",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def merge_search(search_dir, resume):
    """Мерж r{resume}_p*.json (порядок страниц, дедуп по id) -> список items."""
    files = []
    if os.path.isdir(search_dir):
        for name in os.listdir(search_dir):
            m = SEARCH_FILE_RE.match(name)
            if m and ("R" + m.group(1)) == resume:
                files.append((int(m.group(2)), os.path.join(search_dir, name)))
    files.sort()
    items, seen = [], set()
    for _, path in files:
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            continue
        for it in data.get("items", []):
            vid = str(it.get("id", "")).strip()
            if vid and vid not in seen:
                seen.add(vid)
                items.append(it)
    return items


def load_queue(path):
    """JSON-файл очереди: массив ID или объект с fetch_queue (+resume)."""
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, list):
        return [str(x).strip() for x in data if str(x).strip()], ""
    queue = [str(x).strip() for x in data.get("fetch_queue", []) if str(x).strip()]
    return queue, str(data.get("resume", "")).strip()


def count_details(files):
    total = 0
    for p in files:
        try:
            with open(p, encoding="utf-8") as f:
                total += len(json.load(f))
        except Exception:
            pass
    return total


def main():
    ap = argparse.ArgumentParser(description="Сбор деталей вакансий hh.ru по HTTP")
    ap.add_argument("--resume", choices=["R1", "R2"], default="",
                    help="Резюме (R1/R2); обязательно, если не --queue с resume")
    ap.add_argument("--search-dir", default=SEARCH_DIR, help="Каталог поисковых r{N}_p*.json")
    ap.add_argument("--queue", default="", help="JSON-файл очереди ID (массив или triage_{resume}.json)")
    ap.add_argument("--details", nargs="*", default=[], help="Явный список ID (вместо мержа поиска)")
    ap.add_argument("--max", type=int, default=0, help="Лимит деталей за прогон (config fetch.max_per_run)")
    ap.add_argument("--delay-min", type=float, default=0, help="Мин. задержка, с")
    ap.add_argument("--delay-max", type=float, default=0, help="Макс. задержка, с")
    ap.add_argument("--timeout", type=float, default=0, help="Таймаут HTTP, с")
    ap.add_argument("--batch", type=int, default=0, help="Размер батча вывода")
    ap.add_argument("--out-prefix", default="", help="Префикс файлов (по умолчанию details_r{N})")
    ap.add_argument("--include-known", action="store_true", help="Не пропускать ID из state.json")
    ap.add_argument("--data-dir", default=storage.DATA_DIR)
    ap.add_argument("--json", action="store_true", help="Компактный JSON-контракт в stdout")
    args = ap.parse_args()

    cfg = storage.load_config().get("fetch", {})
    delay_min = args.delay_min or cfg.get("delay_min", 1.5)
    delay_max = args.delay_max or cfg.get("delay_max", 2.5)
    if delay_max < delay_min:
        delay_max = delay_min
    timeout = args.timeout or cfg.get("timeout", 25)
    batch = args.batch or cfg.get("batch", 10)
    max_n = args.max or cfg.get("max_per_run", 100)

    excluded_count = 0
    if args.queue:
        try:
            candidates, q_resume = load_queue(args.queue)
        except Exception as e:
            print(json.dumps({"status": "error", "summary": {},
                              "errors": ["ошибка чтения очереди %s: %s"
                                         % (args.queue, e)]}, ensure_ascii=False))
            sys.exit(1)
        resume = args.resume or q_resume or "R1"
        seen, uniq = set(), []
        for vid in candidates:
            if vid and vid not in seen:
                seen.add(vid)
                uniq.append(vid)
        candidates = uniq
    elif args.details:
        resume = args.resume or "R1"
        seen, candidates = set(), []
        for vid in args.details:
            vid = str(vid).strip()
            if vid and vid not in seen:
                seen.add(vid)
                candidates.append(vid)
    else:
        if not args.resume:
            print(json.dumps({"status": "error", "summary": {},
                              "errors": ["нужен --resume R1|R2, --queue или --details"]},
                             ensure_ascii=False))
            sys.exit(1)
        resume = args.resume
        items = merge_search(args.search_dir, resume)
        known = set() if args.include_known else set(
            storage.load_state(args.data_dir)["processed"].get(resume, []))
        excl_entries = storage.load_excluded_companies(
            os.path.join(args.data_dir, "PROFILE.md"))
        candidates = []
        for it in items:
            vid = str(it.get("id", "")).strip()
            if not vid or vid in known:
                continue
            if storage.company_is_excluded(it.get("company", ""), excl_entries):
                excluded_count += 1
                continue
            candidates.append(vid)

    if not candidates:
        print(json.dumps({"status": "ok",
                          "summary": {"resume": resume, "candidates": 0, "fetched": 0,
                                      "failed": [], "closed": [], "excluded": excluded_count,
                                      "captcha": False, "files": []},
                          "errors": []}, ensure_ascii=False))
        return

    prefix = args.out_prefix or ("details_" + resume.lower())
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = args.search_dir
    os.makedirs(out_dir, exist_ok=True)

    failed, closed, files = [], [], []
    batch_no, buf = 0, []
    captcha = False

    def flush():
        nonlocal batch_no, buf
        if not buf:
            return
        batch_no += 1
        path = os.path.join(out_dir, "%s_%s_%d.json" % (prefix, ts, batch_no))
        with open(path, "w", encoding="utf-8") as f:
            json.dump(buf, f, ensure_ascii=False, indent=2)
        files.append(path)
        storage.mark_processed(resume, [d["id"] for d in buf], data_dir=args.data_dir)
        buf.clear()

    todo = candidates[:max_n]
    for n, vid in enumerate(todo):
        time.sleep(random.uniform(delay_min, delay_max))
        html, err, done = None, "", False
        for attempt in (1, 2):
            try:
                html = http_get("https://hh.ru/vacancy/%s" % vid, timeout, n + attempt)
                done = True
                break
            except urllib.error.HTTPError as e:
                if e.code in (404, 410):
                    closed.append(vid)
                    done = True
                    break
                err = "HTTP %s" % e.code
            except Exception as e:
                err = "%s: %s" % (type(e).__name__, e)
            if attempt == 1:
                time.sleep(5)
        if not done:
            failed.append({"id": vid, "error": err})
            continue
        if html is None:
            continue
        if CAPTCHA_MARK in html.lower():
            captcha = True
            break
        lines = html_to_lines(html)
        if len(lines) < 20:
            failed.append({"id": vid, "error": "пустая страница (%d строк)" % len(lines)})
            continue
        buf.append(parse_details(lines, vid))
        if len(buf) >= batch:
            flush()
        if not args.json and (n + 1) % 10 == 0:
            print("progress: %d/%d" % (n + 1, len(todo)), file=sys.stderr)

    flush()
    if closed:
        storage.mark_processed(resume, closed, data_dir=args.data_dir)

    total_fetched = count_details(files)
    summary = {
        "resume": resume,
        "candidates": len(candidates),
        "fetched": total_fetched,
        "failed": failed,
        "closed": closed,
        "excluded": excluded_count,
        "captcha": captcha,
        "files": files,
    }
    if args.json:
        print(json.dumps({"status": "captcha" if captcha else "ok",
                          "summary": summary,
                          "errors": [f["id"] for f in failed]}, ensure_ascii=False))
    else:
        print("скачано: %d из %d кандидатов; батчей: %d; ошибок: %d; закрыто: %d; исключено: %d%s"
              % (total_fetched, len(todo), len(files), len(failed), len(closed),
                 excluded_count, "; КАПЧА" if captcha else ""))
    sys.exit(2 if captcha else (1 if total_fetched == 0 and failed else 0))


if __name__ == "__main__":
    main()
