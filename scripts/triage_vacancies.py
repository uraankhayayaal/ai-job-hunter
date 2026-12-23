#!/usr/bin/env python3
"""Детерминированный предфильтр результатов поиска hh.ru (шаг 2, до сбора деталей).

Вход: поисковые JSON r{N}_p*.json (из .scratch/vac/), state.json, PROFILE.md,
config.json (секция triage). Для каждого резюме (R1/R2):
  1. мерж + дедуп по id (порядок страниц);
  2. исключение: компании из «Исключённые компании» (PROFILE.md) и уже
     обработанные ID (state.json processed[resume]) — в блок excluded;
  3. остальные — кандидаты; скоринг по ключевым словам config triage.keywords
     (strong=2, medium=1, word-boundary, case-insensitive) + бонус remote=+1;
  4. очередь сбора fetch_queue = топ max_fetch_queue по убыванию score
     (при равенстве — исходный порядок поиска).

Выход: .scratch/vac/triage_{resume}.json + компактный JSON-контракт в stdout.
Скрипт read-only по data/ (не меняет CSV/state) — запись делает apply_triage.py.

Запуск:
  python3 scripts/triage_vacancies.py [--resume R1|R2|both] [--search-dir DIR]
      [--data-dir DIR] [--max N] [--json]

Коды выхода: 0 = ок; 1 = ошибка (нет поиска / сбой).
"""
import argparse
import datetime
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import storage
import fetch_hh

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SEARCH_DIR = os.path.join(ROOT, ".scratch", "vac")
RESUMES = ["R1", "R2"]
STRONG_PTS = 2
MEDIUM_PTS = 1
REMOTE_BONUS = 1


def _kw_regex(kw):
    return re.compile(r"\b" + re.escape(kw.lower()) + r"\b", re.IGNORECASE)


def score_item(item, keywords):
    """Скоринг вакансии по ключевым словам config (title + company)."""
    text = "%s %s" % (item.get("title", ""), item.get("company", ""))
    score, matched = 0, []
    for tier, pts in (("strong", STRONG_PTS), ("medium", MEDIUM_PTS)):
        for kw in keywords.get(tier, []):
            if _kw_regex(kw).search(text):
                score += pts
                matched.append(kw)
    if item.get("remote"):
        score += REMOTE_BONUS
    return score, matched


def triage_resume(items, resume, cfg, state, excluded_entries):
    """Триаж одного резюме: excluded / candidates / fetch_queue."""
    keywords = cfg.get("triage", {}).get("keywords", {}).get(resume, {})
    max_q = int(cfg.get("triage", {}).get("max_fetch_queue", 50))
    processed = set(state.get("processed", {}).get(resume, []))

    excluded, candidates = [], []
    seen = set()
    for it in items:
        vid = str(it.get("id", "")).strip()
        if not vid or vid in seen:
            continue
        seen.add(vid)
        base = {
            "id": vid,
            "title": it.get("title", ""),
            "company": it.get("company", ""),
            "remote": bool(it.get("remote")),
            "exp": it.get("exp", ""),
        }
        hit = storage.company_is_excluded(it.get("company", ""), excluded_entries)
        if hit:
            excluded.append(dict(base, reason="excluded_company",
                                 excluded_company=hit["name"]))
            continue
        if vid in processed:
            excluded.append(dict(base, reason="processed"))
            continue
        score, matched = score_item(it, keywords)
        candidates.append(dict(base, score=score, matched=matched))

    candidates.sort(key=lambda c: -c["score"])  # стабильно: порядок поиска сохраняется
    fetch_queue = [c["id"] for c in candidates[:max_q]]
    return {
        "excluded": excluded,
        "candidates": candidates,
        "fetch_queue": fetch_queue,
    }


def main():
    ap = argparse.ArgumentParser(description="Предфильтр поиска hh.ru (детерминированный)")
    ap.add_argument("--resume", choices=RESUMES + ["both"], default="both",
                    help="Резюме для триажа (по умолчанию оба)")
    ap.add_argument("--search-dir", default=SEARCH_DIR, help="Каталог r{N}_p*.json")
    ap.add_argument("--data-dir", default=storage.DATA_DIR)
    ap.add_argument("--max", type=int, default=0, help="Лимит fetch_queue (config triage.max_fetch_queue)")
    ap.add_argument("--json", action="store_true", help="Компактный JSON-контракт в stdout")
    args = ap.parse_args()

    cfg = storage.load_config()
    if args.max > 0:
        cfg.setdefault("triage", {})["max_fetch_queue"] = args.max

    errors = []
    state = storage.load_state(args.data_dir)
    excluded_entries = storage.load_excluded_companies(
        os.path.join(args.data_dir, "PROFILE.md"))
    resumes = RESUMES if args.resume == "both" else [args.resume]

    summary = {}
    for resume in resumes:
        items = fetch_hh.merge_search(args.search_dir, resume)
        if not items:
            errors.append("%s: нет поисковых JSON в %s" % (resume, args.search_dir))
            summary[resume] = {"total": 0, "excluded": 0, "candidates": 0,
                               "fetch_queue": 0, "file": ""}
            continue
        res = triage_resume(items, resume, cfg, state, excluded_entries)
        out = {
            "resume": resume,
            "generated": datetime.date.today().isoformat(),
            "total": len(items),
            "excluded": res["excluded"],
            "candidates": res["candidates"],
            "fetch_queue": res["fetch_queue"],
        }
        path = os.path.join(args.search_dir, "triage_%s.json" % resume.lower())
        try:
            os.makedirs(args.search_dir, exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(out, f, ensure_ascii=False, indent=2)
        except Exception as e:
            errors.append("%s: не удалось записать %s: %s" % (resume, path, e))
            path = ""
        summary[resume] = {
            "total": len(items),
            "excluded": len(res["excluded"]),
            "candidates": len(res["candidates"]),
            "fetch_queue": len(res["fetch_queue"]),
            "file": path,
        }

    if args.json:
        print(json.dumps({"status": "error" if errors and not any(
            s["total"] for s in summary.values()) else "ok",
            "summary": summary, "errors": errors}, ensure_ascii=False))
    else:
        for r, s in summary.items():
            print("%s: всего %d, исключено %d, кандидатов %d, очередь %d"
                  % (r, s["total"], s["excluded"], s["candidates"], s["fetch_queue"]))
    sys.exit(0 if any(s["total"] for s in summary.values()) or not resumes else 1)


if __name__ == "__main__":
    main()
