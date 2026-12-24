#!/usr/bin/env python3
"""Детерминированная оркестрация шага 2 (поиск → триаж → пул → очередь сбора).

Склейка существующих модулей (без новой логики):
  1. fetch_hh.merge_search + triage_vacancies.triage_resume — по каждому
     резюме: мерж r{N}_p*.json, исключения (исключённые компании из
     PROFILE.md + обработанные ID из state.json), скоринг по ключевым
     словам config triage.keywords, fetch_queue; результат пишется в
     .scratch/vac/triage_{resume}.json (тот же контракт, что у
     triage_vacancies.py);
  2. apply_triage.pool_phase — строки пула в data/vacancies.csv для всех
     новых ID (исключённые компании → «отсеяна_авто» + пометка в state.json).

Чего скрипт НЕ делает (оркестратор, по порядку):
  - сам поиск: Playwright MCP, extract_search.js → .scratch/vac/r{N}_p*.json;
  - сбор деталей: python3 scripts/fetch_hh.py --queue .scratch/vac/triage_{resume}.json;
  - LLM-классификацию деталей (3 слоя требований, релевантность, fit_score 1–10)
    → JSON-массив [{id, req_common, req_key, req_niche, relevance, important, fit_score}]
    → .scratch/vac/cls_{resume}_NN.json → scripts/merge_classified.py (мерж/дедуп);
  - фазу research: python3 scripts/apply_triage.py --resume R{N} --classified PATH;
  - топ-10: python3 scripts/pick_top10.py --resume R{N} --top 10 --json.

Запуск:
  python3 scripts/pipeline.py [--resume R1|R2|both] [--search-dir DIR]
      [--data-dir DIR] [--max N] [--json]

Коды выхода: 0 = ок (обработано хотя бы одно резюме); 1 = ошибка.
"""
import argparse
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import storage
import fetch_hh
import triage_vacancies
import apply_triage

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SEARCH_DIR = os.path.join(ROOT, ".scratch", "vac")
RESUMES = ["R1", "R2"]


def run_resume(resume, cfg, state, excluded_entries, search_dir, data_dir, max_q=0):
    """Триаж + пул для одного резюме. Возвращает dict, не вызывает sys.exit."""
    items = fetch_hh.merge_search(search_dir, resume)
    if not items:
        return {"resume": resume,
                "error": "нет поисковых JSON r{N}_p*.json в %s" % search_dir,
                "total": 0, "excluded": 0, "candidates": 0,
                "fetch_queue": [], "triage_file": "", "next": "",
                "pool_created": 0, "pool_updated": 0, "excluded_marked": 0}

    tri_cfg = json.loads(json.dumps(cfg))  # копия: не мутировать оригинал
    if max_q > 0:
        tri_cfg.setdefault("triage", {})["max_fetch_queue"] = max_q

    res = triage_vacancies.triage_resume(items, resume, tri_cfg, state, excluded_entries)
    out = {
        "resume": resume,
        "generated": datetime.date.today().isoformat(),
        "total": len(items),
        "excluded": res["excluded"],
        "candidates": res["candidates"],
        "fetch_queue": res["fetch_queue"],
    }
    triage_file = os.path.join(search_dir, "triage_%s.json" % resume.lower())
    try:
        os.makedirs(search_dir, exist_ok=True)
        with open(triage_file, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=2)
    except Exception as e:
        return {"resume": resume,
                "error": "не удалось записать %s: %s" % (triage_file, e),
                "total": len(items), "excluded": len(res["excluded"]),
                "candidates": len(res["candidates"]),
                "fetch_queue": res["fetch_queue"], "triage_file": "", "next": "",
                "pool_created": 0, "pool_updated": 0, "excluded_marked": 0}

    created, updated, excluded_marked = apply_triage.pool_phase(out, resume, data_dir)
    nxt = ("python3 scripts/fetch_hh.py --queue %s --json" % triage_file
           if res["fetch_queue"] else "")
    return {
        "resume": resume, "error": "",
        "total": len(items),
        "excluded": len(res["excluded"]),
        "candidates": len(res["candidates"]),
        "fetch_queue": res["fetch_queue"],
        "triage_file": triage_file, "next": nxt,
        "pool_created": created, "pool_updated": updated,
        "excluded_marked": excluded_marked,
    }


def run(resumes, data_dir, search_dir, max_q=0, cfg=None):
    """Триаж + пул для списка резюме. Возвращает результат (dict)."""
    if cfg is None:
        cfg = storage.load_config()
    state = storage.load_state(data_dir)
    excluded_entries = storage.load_excluded_companies(
        os.path.join(data_dir, "PROFILE.md"))

    summary, errors = {}, []
    for resume in resumes:
        r = run_resume(resume, cfg, state, excluded_entries, search_dir, data_dir, max_q)
        if r["error"]:
            errors.append("%s: %s" % (resume, r["error"]))
        summary[resume] = r

    status = "ok" if any(not s["error"] for s in summary.values()) else "error"
    return {"status": status, "summary": summary, "errors": errors}


def main():
    ap = argparse.ArgumentParser(
        description="Оркестрация шага 2: поиск → триаж → пул → очередь сбора")
    ap.add_argument("--resume", choices=RESUMES + ["both"], default="both")
    ap.add_argument("--search-dir", default=SEARCH_DIR)
    ap.add_argument("--data-dir", default=storage.DATA_DIR)
    ap.add_argument("--max", type=int, default=0,
                    help="лимит fetch_queue (config triage.max_fetch_queue)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    resumes = RESUMES if args.resume == "both" else [args.resume]
    result = run(resumes, args.data_dir, args.search_dir, args.max)

    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        for r in resumes:
            s = result["summary"][r]
            if s["error"]:
                print("%s: ОШИБКА %s" % (r, s["error"]))
            else:
                print("%s: всего %d, исключено %d, кандидатов %d, очередь %d | "
                      "пул: создано %d, обновлено %d, помечено %d"
                      % (r, s["total"], s["excluded"], s["candidates"],
                         len(s["fetch_queue"]), s["pool_created"],
                         s["pool_updated"], s["excluded_marked"]))
                if s["next"]:
                    print("  дальше: %s" % s["next"])
        for e in result["errors"]:
            print("ERROR: %s" % e)
    sys.exit(0 if result["status"] == "ok" else 1)


if __name__ == "__main__":
    main()
