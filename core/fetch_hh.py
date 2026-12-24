"""Автономный сбор деталей вакансий hh.ru по обычному HTTP (без браузера).

Ключевые факты (проверено пробами, см. probe_hh.py):
  - страницы деталей (hh.ru/vacancy/{id}) отдаются SSR и работают БЕЗ авторизации;
  - поиск по resume_hash требует залогиненной сессии → поиск остаётся на
    Playwright MCP (extract_search.js); fetch_hh получает поисковые JSON
    (r{1,2}_p*.json) из .scratch/vac/, отфильтровывает уже обработанные ID
    (state.json) и детали новых по HTTP.

Конкурентность (asyncio + httpx):
  - до `concurrency` параллельных запросов (config fetch.concurrency, по умолч. 2);
  - задержка перед каждым запросом uniform(delay_min, delay_max)
    (config fetch.delay_min/delay_max, по умолч. 1.2..2.2);
  - одна повторная попытка при сетевой ошибке / 429 / 5xx (backoff 5 c);
  - 404/410 → закрыта; капча → стоп всех запросов, сохранить скачанное, exit 2;
  - лимит деталей за прогон `batch_limit` (config fetch.batch_limit, по умолч. 50);
  - --cooldown N — пауза N секунд перед стартом (между прогонами R1/R2).

Поток:
  1. источник кандидатов:
     a) --queue PATH — JSON-файл (массив ID или triage_{resume}.json с
        fetch_queue; resume берётся из файла, если не задан --resume);
     b) --details ID... — явный список;
     c) иначе мерж поиска r{resume}_p*.json (порядок страниц, дедуп по id);
  2. исключение ID из state processed[resume] (если не --include-known)
     и компаний из «Исключённые компании» PROFILE.md (в режиме мержа поиска);
  3. детали пишутся батчами по `batch` в {out-prefix}_{ts}_{k}.json;
     после каждого батча — mark_processed (идемпотентность при перезапуске);
  4. ротация UA, timeout, одна повторная попытка при сетевой ошибке.

Запуск:
  python3 -m core.fetch_hh --resume R1 [--max N] [--json]
  python3 -m core.fetch_hh --queue .scratch/vac/triage_r1.json --json
  python3 -m core.fetch_hh --queue .scratch/vac/triage_r2.json --cooldown 10 --json
  python3 -m core.fetch_hh --details 123 456 --resume R1   # явный список ID
  python3 -m core.fetch_hh --resume R1 --include-known     # пере-сбор

Ядро — чистые функции (merge_search/load_queue/dedupe_ids/build_candidates/
process_html/count_details) + FetchState (мутации под asyncio.Lock) +
async fetch_one/run_fetch. CLI — main(). Коды выхода: 0 = ок; 2 = капча;
1 = ошибка (все кандидаты упали / нет аргументов).
"""
from __future__ import annotations

import argparse
import asyncio
import datetime
import json
import os
import random
import re
import sys
import time

import httpx

from core.profile import company_is_excluded
from core.sources.hh_text import CAPTCHA_MARK, html_to_lines, parse_details
from core.storage.base import Storage
from core.workspace import Workspace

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


def merge_search(search_dir: str, resume: str) -> list[dict]:
    """Мерж r{resume}_p*.json (порядок страниц, дедуп по id) -> список items."""
    files: list[tuple[int, str]] = []
    if os.path.isdir(search_dir):
        for name in os.listdir(search_dir):
            m = SEARCH_FILE_RE.match(name)
            if m and ("R" + m.group(1)) == resume:
                files.append((int(m.group(2)), os.path.join(search_dir, name)))
    files.sort()
    items: list[dict] = []
    seen: set[str] = set()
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


def load_queue(path: str) -> tuple[list[str], str]:
    """JSON-файл очереди: массив ID или объект с fetch_queue (+resume)."""
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, list):
        return [str(x).strip() for x in data if str(x).strip()], ""
    queue = [str(x).strip() for x in data.get("fetch_queue", []) if str(x).strip()]
    return queue, str(data.get("resume", "")).strip()


def count_details(files: list[str]) -> int:
    total = 0
    for p in files:
        try:
            with open(p, encoding="utf-8") as f:
                total += len(json.load(f))
        except Exception:
            pass
    return total


def dedupe_ids(ids: list[str]) -> list[str]:
    """Дедуп списка ID с сохранением порядка."""
    seen: set[str] = set()
    out: list[str] = []
    for vid in ids:
        vid = str(vid).strip()
        if vid and vid not in seen:
            seen.add(vid)
            out.append(vid)
    return out


def build_candidates(
    items: list[dict],
    resume: str,
    include_known: bool,
    storage: Storage,
) -> tuple[list[str], int]:
    """Фильтр поисковых items: known ID (state) + исключённые компании.

    Возвращает (candidates, excluded_count).
    """
    known = set() if include_known else set(
        storage.load_state()["processed"].get(resume, []))
    excl_entries = storage.load_excluded_companies()
    candidates: list[str] = []
    excluded = 0
    for it in items:
        vid = str(it.get("id", "")).strip()
        if not vid or vid in known:
            continue
        if company_is_excluded(it.get("company", ""), excl_entries):
            excluded += 1
            continue
        candidates.append(vid)
    return candidates, excluded


def process_html(html: str, vid: str) -> tuple[dict | None, str, bool]:
    """HTML страницы деталей -> detail dict.

    Возвращает (detail, err, captcha): detail=None при неудаче.
    """
    if CAPTCHA_MARK in html.lower():
        return None, "", True
    lines = html_to_lines(html)
    if len(lines) < 20:
        return None, f"пустая страница ({len(lines)} строк)", False
    return parse_details(lines, vid), "", False


class FetchState:
    """Накопление результатов + батч-запись (мутации под asyncio.Lock)."""

    def __init__(self, prefix: str, ts: str, out_dir: str, batch: int,
                 resume: str, storage: Storage):
        self.prefix, self.ts, self.out_dir = prefix, ts, out_dir
        self.batch, self.resume, self.storage = batch, resume, storage
        self.buf: list[dict] = []
        self.files: list[str] = []
        self.failed: list[dict] = []
        self.closed: list[str] = []
        self.batch_no, self.completed, self.captcha = 0, 0, False

    def record_closed(self, vid: str) -> None:
        self.closed.append(vid)

    def record_failed(self, vid: str, err: str) -> None:
        self.failed.append({"id": vid, "error": err})

    def add_detail(self, d: dict) -> None:
        self.buf.append(d)
        if len(self.buf) >= self.batch:
            self.flush()

    def flush(self) -> None:
        if not self.buf:
            return
        self.batch_no += 1
        path = os.path.join(self.out_dir, f"{self.prefix}_{self.ts}_{self.batch_no}.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.buf, f, ensure_ascii=False, indent=2)
        self.files.append(path)
        self.storage.mark_processed(self.resume, [d["id"] for d in self.buf])
        self.buf.clear()


async def fetch_one(client, idx: int, vid: str, sem, stop_evt, lock, st: FetchState,
                    timeout: float, delay_min: float, delay_max: float,
                    progress_json: bool, total: int) -> None:
    async with sem:
        if stop_evt.is_set():
            return
        headers = dict(BASE_HEADERS)
        headers["User-Agent"] = UA_LIST[idx % len(UA_LIST)]
        url = f"https://hh.ru/vacancy/{vid}"
        html, err, closed = None, "", False
        for attempt in (1, 2):
            if stop_evt.is_set():
                return
            try:
                await asyncio.sleep(random.uniform(delay_min, delay_max))
                r = await client.get(url, headers=headers)
                if r.status_code in (404, 410):
                    closed = True
                    break
                if r.status_code in RETRY_STATUSES:
                    err = f"HTTP {r.status_code}"
                    if attempt == 1:
                        await asyncio.sleep(5)
                        continue
                    break
                if r.status_code != 200:
                    err = f"HTTP {r.status_code}"
                    break
                html = r.text
                break
            except Exception as e:
                err = f"{type(e).__name__}: {e}"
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
                print(f"progress: {st.completed}/{total}", file=sys.stderr)


async def run_fetch(todo: list[str], concurrency: int, timeout: float,
                    delay_min: float, delay_max: float, st: FetchState,
                    progress_json: bool) -> None:
    sem = asyncio.Semaphore(concurrency)
    stop_evt = asyncio.Event()
    lock = asyncio.Lock()
    async with httpx.AsyncClient(follow_redirects=True, timeout=timeout) as client:
        tasks = [
            asyncio.ensure_future(fetch_one(
                client, i, vid, sem, stop_evt, lock, st, timeout,
                delay_min, delay_max, progress_json, len(todo)))
            for i, vid in enumerate(todo)
        ]
        await asyncio.gather(*tasks)
    async with lock:
        st.flush()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Сбор деталей вакансий hh.ru по HTTP (конкурентный)")
    ap.add_argument("--resume", choices=["R1", "R2"], default="",
                    help="Резюме (R1/R2); обязательно, если не --queue с resume")
    ap.add_argument("--search-dir", default=SEARCH_DIR, help="Каталог поисковых r{N}_p*.json")
    ap.add_argument("--queue", default="", help="JSON-файл очереди ID (массив или triage_{resume}.json)")
    ap.add_argument("--details", nargs="*", default=[], help="Явный список ID (вместо мержа поиска)")
    ap.add_argument("--max", type=int, default=0, help="Лимит деталей за прогон (config fetch.batch_limit)")
    ap.add_argument("--concurrency", type=int, default=0,
                    help="Параллельных запросов (config fetch.concurrency)")
    ap.add_argument("--delay-min", type=float, default=0,
                    help="Мин. задержка перед запросом, с (config fetch.delay_min)")
    ap.add_argument("--delay-max", type=float, default=0,
                    help="Макс. задержка перед запросом, с (config fetch.delay_max)")
    ap.add_argument("--cooldown", type=float, default=0,
                    help="Пауза перед стартом, с (между прогонами R1/R2)")
    ap.add_argument("--timeout", type=float, default=0, help="Таймаут HTTP, с")
    ap.add_argument("--batch", type=int, default=0, help="Размер батча вывода")
    ap.add_argument("--out-prefix", default="", help="Префикс файлов (по умолчанию details_r{N})")
    ap.add_argument("--include-known", action="store_true", help="Не пропускать ID из state.json")
    ap.add_argument("--data-dir", default=None, help="Каталог данных (по умолчанию <root>/data)")
    ap.add_argument("--json", action="store_true", help="Компактный JSON-контракт в stdout")
    args = ap.parse_args(argv)

    ws = Workspace(user_id=1, data_dir=args.data_dir)
    try:
        cfg = ws.config.get("fetch", {})
        concurrency = args.concurrency or cfg.get("concurrency", 2)
        if concurrency < 1:
            concurrency = 1
        delay_min = args.delay_min or cfg.get("delay_min", 1.2)
        delay_max = args.delay_max or cfg.get("delay_max", 2.2)
        if delay_max < delay_min:
            delay_max = delay_min
        timeout = args.timeout or cfg.get("timeout", 25)
        batch = args.batch or cfg.get("batch", 10)
        max_n = args.max or cfg.get("batch_limit", 50)

        excluded_count = 0
        if args.queue:
            try:
                candidates, q_resume = load_queue(args.queue)
            except Exception as e:
                print(json.dumps({"status": "error", "summary": {},
                                  "errors": [f"ошибка чтения очереди {args.queue}: {e}"]},
                                 ensure_ascii=False))
                return 1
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
                return 1
            resume = args.resume
            items = merge_search(args.search_dir, resume)
            candidates, excluded_count = build_candidates(
                items, resume, args.include_known, ws.storage)

        if not candidates:
            print(json.dumps({"status": "ok",
                              "summary": {"resume": resume, "candidates": 0, "fetched": 0,
                                          "failed": [], "closed": [], "excluded": excluded_count,
                                          "captcha": False, "files": []},
                              "errors": []}, ensure_ascii=False))
            return 0

        prefix = args.out_prefix or ("details_" + resume.lower())
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        out_dir = args.search_dir
        os.makedirs(out_dir, exist_ok=True)

        st = FetchState(prefix, ts, out_dir, batch, resume, ws.storage)
        todo = candidates[:max_n]
        if args.cooldown > 0:
            time.sleep(args.cooldown)
        asyncio.run(run_fetch(todo, concurrency, timeout, delay_min, delay_max, st, args.json))
        if st.closed:
            ws.storage.mark_processed(resume, st.closed)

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
            print(f"скачано: {total_fetched} из {len(todo)} кандидатов; батчей: {len(st.files)}; "
                  f"ошибок: {len(st.failed)}; закрыто: {len(st.closed)}; "
                  f"исключено: {excluded_count}" + ("; КАПЧА" if st.captcha else ""))
        return 2 if st.captcha else (1 if total_fetched == 0 and st.failed else 0)
    finally:
        ws.close()


if __name__ == "__main__":
    sys.exit(main())
