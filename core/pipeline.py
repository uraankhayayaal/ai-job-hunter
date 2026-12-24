"""Детерминированная оркестрация шага 2 (поиск → триаж → пул → очередь сбора).

Склейка существующих модулей (без новой логики):
  1. triage_vacancies.merge_search + triage_vacancies.triage_resume — по
     каждому резюме: мерж r{N}_p*.json, исключения (исключённые компании из
     PROFILE.md + обработанные ID из state.json), скоринг по ключевым словам
     config triage.keywords, fetch_queue; результат пишется в
     .scratch/vac/triage_{resume}.json (тот же контракт, что у
     triage_vacancies.py);
  2. apply_triage.pool_phase — строки пула в vacancies для всех новых ID
     (исключённые компании → «отсеяна_авто» + пометка в state).

Чего модуль НЕ делает (оркестратор, по порядку):
  - сам поиск: Playwright MCP, extract_search.js → .scratch/vac/r{N}_p*.json;
  - сбор деталей: python3 scripts/fetch_hh.py --queue .scratch/vac/triage_{resume}.json;
  - LLM-классификацию деталей (3 слоя требований, релевантность, fit_score 1–10)
    → JSON-массив [{id, req_common, req_key, req_niche, relevance, important, fit_score}]
    → .scratch/vac/cls_{resume}_NN.json → scripts/merge_classified.py (мерж/дедуп);
  - фазу research: python3 scripts/apply_triage.py --resume R{N} --classified PATH;
  - топ-10: python3 scripts/pick_top10.py --resume R{N} --top 10 --json.

Ядро — run/run_resume: принимают Storage + cfg. CLI — main().
Коды выхода: 0 = ок (обработано хотя бы одно резюме); 1 = ошибка.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import sys

from core.apply_triage import pool_phase
from core.storage.base import Storage
from core.triage_vacancies import merge_search, triage_resume
from core.workspace import Workspace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SEARCH_DIR = os.path.join(ROOT, ".scratch", "vac")
RESUMES = ["R1", "R2"]


def run_resume(
    resume: str,
    cfg: dict,
    state: dict,
    excluded_entries: list[dict],
    search_dir: str,
    storage: Storage,
    max_q: int = 0,
) -> dict:
    """Триаж + пул для одного резюме. Возвращает dict, не вызывает sys.exit."""
    items = merge_search(search_dir, resume)
    if not items:
        return {"resume": resume,
                "error": f"нет поисковых JSON r{{N}}_p*.json в {search_dir}",
                "total": 0, "excluded": 0, "candidates": 0,
                "fetch_queue": [], "triage_file": "", "next": "",
                "pool_created": 0, "pool_updated": 0, "excluded_marked": 0}

    tri_cfg = json.loads(json.dumps(cfg))  # копия: не мутировать оригинал
    if max_q > 0:
        tri_cfg.setdefault("triage", {})["max_fetch_queue"] = max_q

    res = triage_resume(items, resume, tri_cfg, state, excluded_entries)
    out = {
        "resume": resume,
        "generated": datetime.date.today().isoformat(),
        "total": len(items),
        "excluded": res["excluded"],
        "candidates": res["candidates"],
        "fetch_queue": res["fetch_queue"],
    }
    triage_file = os.path.join(search_dir, f"triage_{resume.lower()}.json")
    try:
        os.makedirs(search_dir, exist_ok=True)
        with open(triage_file, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=2)
    except Exception as e:
        return {"resume": resume,
                "error": f"не удалось записать {triage_file}: {e}",
                "total": len(items), "excluded": len(res["excluded"]),
                "candidates": len(res["candidates"]),
                "fetch_queue": res["fetch_queue"], "triage_file": "", "next": "",
                "pool_created": 0, "pool_updated": 0, "excluded_marked": 0}

    created, updated, excluded_marked = pool_phase(out, resume, storage)
    nxt = (f"python3 scripts/fetch_hh.py --queue {triage_file} --json"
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


def run(
    resumes: list[str],
    search_dir: str,
    storage: Storage,
    cfg: dict,
    max_q: int = 0,
) -> dict:
    """Триаж + пул для списка резюме. Возвращает результат (dict)."""
    state = storage.load_state()
    excluded_entries = storage.load_excluded_companies()

    summary: dict[str, dict] = {}
    errors: list[str] = []
    for resume in resumes:
        r = run_resume(resume, cfg, state, excluded_entries, search_dir, storage, max_q)
        if r["error"]:
            errors.append(f"{resume}: {r['error']}")
        summary[resume] = r

    status = "ok" if any(not s["error"] for s in summary.values()) else "error"
    return {"status": status, "summary": summary, "errors": errors}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Оркестрация шага 2: поиск → триаж → пул → очередь сбора")
    ap.add_argument("--resume", choices=RESUMES + ["both"], default="both")
    ap.add_argument("--search-dir", default=SEARCH_DIR)
    ap.add_argument("--data-dir", default=None,
                    help="Каталог данных (по умолчанию <root>/data)")
    ap.add_argument("--max", type=int, default=0,
                    help="лимит fetch_queue (config triage.max_fetch_queue)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    ws = Workspace(user_id=1, data_dir=args.data_dir)
    try:
        resumes = RESUMES if args.resume == "both" else [args.resume]
        result = run(resumes, args.search_dir, ws.storage, ws.config, args.max)

        if args.json:
            print(json.dumps(result, ensure_ascii=False))
        else:
            for r in resumes:
                s = result["summary"][r]
                if s["error"]:
                    print(f"{r}: ОШИБКА {s['error']}")
                else:
                    print(f"{r}: всего {s['total']}, исключено {s['excluded']}, "
                          f"кандидатов {s['candidates']}, очередь {len(s['fetch_queue'])} | "
                          f"пул: создано {s['pool_created']}, обновлено {s['pool_updated']}, "
                          f"помечено {s['excluded_marked']}")
                    if s["next"]:
                        print(f"  дальше: {s['next']}")
            for e in result["errors"]:
                print(f"ERROR: {e}")
        return 0 if result["status"] == "ok" else 1
    finally:
        ws.close()


if __name__ == "__main__":
    sys.exit(main())
