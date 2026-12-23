#!/usr/bin/env python3
"""Автономный сбор деталей вакансий hh.ru по обычному HTTP (без браузера).

Ключевые факты (проверено пробами, см. probe_hh.py):
  - страницы деталей (hh.ru/vacancy/{id}) отдаются SSR и работают БЕЗ авторизации;
  - поиск по resume_hash требует залогиненной сессии → поиск остаётся на
    Playwright MCP (extract_search.js); fetch_hh.py получает поисковые JSON
    (r{1,2}_p*.json) из .scratch/vac/, отфильтровывает уже обработанные ID
    (state.json) и детали новых по HTTP.

Конкурентность (asyncio + httpx):
  - до `concurrency` параллельных запросов (config fetch.concurrency, по умолч. 5);
  - джиттер перед каждым запросом uniform(0, jitter_max) (config fetch.jitter_max, 0.5);
  - одна повторная попытка при сетевой ошибке / 429 / 5xx (backoff 5 c);
  - 404/410 → закрыта; капча → стоп всех запросов, сохранить скачанное, exit 2;
  - legacy-режим: --delay-min/--delay-max > 0 → concurrency=1,
    задержка = delay_min..delay_max (старое поведение).

Поток:
  1. источник кандидатов:
     a) --queue PATH — JSON-файл (массив ID или triage_{resume}.json с
        fetch_queue; resume берётся из файла, если не задан --resume);
     b) --details ID... — явный список;
     c) иначе мерж поиска r{resume}_p*.json (порядок страниц, дедуп по id);
  2. исключение ID из state.json processed[resume] (если не --include-known)
     и компаний из «Исключённые компании» PROFILE.md (в режиме мержа поиска);
  3. детали пишутся батчами по `batch` в {out-prefix}_{ts}_{k}.json;
     после каждого батча — mark_processed (идемпотентность при перезапуске);
  4. ротация UA, timeout, одна повторная попытка при сетевой ошибке.

Запуск:
  python3 scripts/fetch_hh.py --resume R1 [--max N] [--json]
  python3 scripts/fetch_hh.py --queue .scratch/vac/triage_r1.json --json
  python3 scripts/fetch_hh.py --details 123 456 --resume R1   # явный список ID
  python3 scripts/fetch_hh.py --resume R1 --include-known     # пере-сбор

Коды выхода: 0 = ок; 2 = капча; 1 = ошибка (все кандидаты упали).
"""
import argparse
import asyncio
import datetime
import json
import os
import random
import re
import sys

import httpx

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
RETRY_STATUSES = (429, 500, 502, 503, 504)
BASE_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ru,en;q=0.8",
}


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


def dedupe_ids(ids):
    """Дедуп списка ID с сохранением порядка."""
    seen, out = set(), []
    for vid in ids:
        vid = str(vid).strip()
        if vid and vid not in seen:
            seen.add(vid)
            out.append(vid)
    return out


def build_candidates(items, resume, include_known, data_dir):
    """Фильтр поисковых items: known ID (state.json) + исключённые компании.

    Возвращает (candidates, excluded_count).
    """
    known = set() if include_known else set(
        storage.load_state(data_dir)["processed"].get(resume, []))
    excl_entries = storage.load_excluded_companies(
        os.path.join(data_dir, "PROFILE.md"))
    candidates, excluded = [], 0
    for it in items:
        vid = str(it.get("id", "")).strip()
        if not vid or vid in known:
            continue
        if storage.company_is_excluded(it.get("company", ""), excl_entries):
            excluded += 1
            continue
        candidates.append(vid)
    return candidates, excluded


def process_html(html, vid):
    """HTML страницы деталей -> detail dict.

    Возвращает (detail, err, captcha): detail=None при неудаче.
    """
    if CAPTCHA_MARK in html.lower():
        return None, "", True
    lines = html_to_lines(html)
    if len(lines) < 20:
        return None, "пустая страница (%d строк)" % len(lines), False
    return parse_details(lines, vid), "", False


class FetchState:
    """Накопление результатов + батч-запись (мутации под asyncio.Lock)."""

    def __init__(self, prefix, ts, out_dir, batch, resume, data_dir):
        self.prefix, self.ts, self.out_dir = prefix, ts, out_dir
        self.batch, self.resume, self.data_dir = batch, resume, data_dir
        self.buf, self.files, self.failed, self.closed = [], [], [], []
        self.batch_no, self.completed, self.captcha = 0, 0, False

    def record_closed(self, vid):
        self.closed.append(vid)

    def record_failed(self, vid, err):
        self.failed.append({"id": vid, "error": err})

    def add_detail(self, d):
        self.buf.append(d)
        if len(self.buf) >= self.batch:
            self.flush()

    def flush(self):
        if not self.buf:
            return
        self.batch_no += 1
        path = os.path.join(self.out_dir, "%s_%s_%d.json" % (self.prefix, self.ts, self.batch_no))
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.buf, f, ensure_ascii=False, indent=2)
        self.files.append(path)
        storage.mark_processed(self.resume, [d["id"] for d in self.buf], data_dir=self.data_dir)
        self.buf.clear()


async def fetch_one(client, idx, vid, sem, stop_evt, lock, st, timeout,
                    jitter_min, jitter_max, progress_json, total):
    async with sem:
        if stop_evt.is_set():
            return
        headers = dict(BASE_HEADERS)
        headers["User-Agent"] = UA_LIST[idx % len(UA_LIST)]
        url = "https://hh.ru/vacancy/%s" % vid
        html, err, closed = None, "", False
        for attempt in (1, 2):
            if stop_evt.is_set():
                return
            try:
                await asyncio.sleep(random.uniform(jitter_min, jitter_max))
                r = await client.get(url, headers=headers)
                if r.status_code in (404, 410):
                    closed = True
                    break
                if r.status_code in RETRY_STATUSES:
                    err = "HTTP %s" % r.status_code
                    if attempt == 1:
                        await asyncio.sleep(5)
                        continue
                    break
                if r.status_code != 200:
                    err = "HTTP %s" % r.status_code
                    break
                html = r.text
                break
            except Exception as e:
                err = "%s: %s" % (type(e).__name__, e)
                if attempt == 1:
                    await asyncio.sleep(5)
        async with lock:
            st.completed += 1
            if closed:
                st.record_closed(vid)
            elif html is None:
                st.record_failed(vid, err)
            else:
                detail, perr, captcha = process_html(html, vid)
                if captcha:
                    st.captcha = True
                    stop_evt.set()
                elif detail is None:
                    st.record_failed(vid, perr)
                else:
                    st.add_detail(detail)
            if not progress_json and st.completed % 10 == 0:
                print("progress: %d/%d" % (st.completed, total), file=sys.stderr)


async def run_fetch(todo, concurrency, timeout, jitter_min, jitter_max, st, progress_json):
    sem = asyncio.Semaphore(concurrency)
    stop_evt = asyncio.Event()
    lock = asyncio.Lock()
    async with httpx.AsyncClient(follow_redirects=True, timeout=timeout) as client:
        tasks = [
            asyncio.ensure_future(fetch_one(
                client, i, vid, sem, stop_evt, lock, st, timeout,
                jitter_min, jitter_max, progress_json, len(todo)))
            for i, vid in enumerate(todo)
        ]
        await asyncio.gather(*tasks)
    async with lock:
        st.flush()


def main():
    ap = argparse.ArgumentParser(description="Сбор деталей вакансий hh.ru по HTTP (конкурентный)")
    ap.add_argument("--resume", choices=["R1", "R2"], default="",
                    help="Резюме (R1/R2); обязательно, если не --queue с resume")
    ap.add_argument("--search-dir", default=SEARCH_DIR, help="Каталог поисковых r{N}_p*.json")
    ap.add_argument("--queue", default="", help="JSON-файл очереди ID (массив или triage_{resume}.json)")
    ap.add_argument("--details", nargs="*", default=[], help="Явный список ID (вместо мержа поиска)")
    ap.add_argument("--max", type=int, default=0, help="Лимит деталей за прогон (config fetch.max_per_run)")
    ap.add_argument("--concurrency", type=int, default=0,
                    help="Параллельных запросов (config fetch.concurrency)")
    ap.add_argument("--jitter-max", type=float, default=0,
                    help="Макс. джиттер перед запросом, с (config fetch.jitter_max)")
    ap.add_argument("--delay-min", type=float, default=0,
                    help="Мин. задержка, с (legacy: >0 -> последовательный режим)")
    ap.add_argument("--delay-max", type=float, default=0,
                    help="Макс. задержка, с (legacy: >0 -> последовательный режим)")
    ap.add_argument("--timeout", type=float, default=0, help="Таймаут HTTP, с")
    ap.add_argument("--batch", type=int, default=0, help="Размер батча вывода")
    ap.add_argument("--out-prefix", default="", help="Префикс файлов (по умолчанию details_r{N})")
    ap.add_argument("--include-known", action="store_true", help="Не пропускать ID из state.json")
    ap.add_argument("--data-dir", default=storage.DATA_DIR)
    ap.add_argument("--json", action="store_true", help="Компактный JSON-контракт в stdout")
    args = ap.parse_args()

    cfg = storage.load_config().get("fetch", {})
    concurrency = args.concurrency or cfg.get("concurrency", 5)
    jitter_max = args.jitter_max or cfg.get("jitter_max", 0.5)
    if args.delay_min > 0 or args.delay_max > 0:
        # legacy-режим: последовательно с задержками delay_min..delay_max
        delay_min = args.delay_min or cfg.get("delay_min", 1.5)
        delay_max = args.delay_max or cfg.get("delay_max", 2.5)
        if delay_max < delay_min:
            delay_max = delay_min
        concurrency, jitter_min, jitter_max = 1, delay_min, delay_max
    else:
        jitter_min = 0.0
    if concurrency < 1:
        concurrency = 1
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
        candidates = dedupe_ids(candidates)
        resume = args.resume or q_resume or "R1"
    elif args.details:
        resume = args.resume or "R1"
        candidates = dedupe_ids(args.details)
    else:
        if not args.resume:
            print(json.dumps({"status": "error", "summary": {},
                              "errors": ["нужен --resume R1|R2, --queue или --details"]},
                             ensure_ascii=False))
            sys.exit(1)
        resume = args.resume
        items = merge_search(args.search_dir, resume)
        candidates, excluded_count = build_candidates(items, resume, args.include_known, args.data_dir)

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

    st = FetchState(prefix, ts, out_dir, batch, resume, args.data_dir)
    todo = candidates[:max_n]
    asyncio.run(run_fetch(todo, concurrency, timeout, jitter_min, jitter_max, st, args.json))
    if st.closed:
        storage.mark_processed(resume, st.closed, data_dir=args.data_dir)

    total_fetched = count_details(st.files)
    summary = {
        "resume": resume,
        "candidates": len(candidates),
        "fetched": total_fetched,
        "failed": st.failed,
        "closed": st.closed,
        "excluded": excluded_count,
        "captcha": st.captcha,
        "files": st.files,
    }
    if args.json:
        print(json.dumps({"status": "captcha" if st.captcha else "ok",
                          "summary": summary,
                          "errors": [f["id"] for f in st.failed]}, ensure_ascii=False))
    else:
        print("скачано: %d из %d кандидатов; батчей: %d; ошибок: %d; закрыто: %d; исключено: %d%s"
              % (total_fetched, len(todo), len(st.files), len(st.failed), len(st.closed),
                 excluded_count, "; КАПЧА" if st.captcha else ""))
    sys.exit(2 if st.captcha else (1 if total_fetched == 0 and st.failed else 0))


if __name__ == "__main__":
    main()
