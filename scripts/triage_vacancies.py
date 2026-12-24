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
     (при равенстве — исходный порядок поиска);
  5. компактные объекты для LLM-классификатора (for_llm_{resume}.json) +
     чанки по --chunk-size (chunk_{resume}_01.json, ...), у каждого кандидата
     pre_matched — драфт 3 слоёв навыков по словарю (extract_skills).

Выход: .scratch/vac/triage_{resume}.json + for_llm_{resume}.json +
chunk_{resume}_NN.json + компактный JSON-контракт в stdout.
Скрипт read-only по data/ (не меняет CSV/state) — запись делает apply_triage.py.

Запуск:
  python3 scripts/triage_vacancies.py [--resume R1|R2|both] [--search-dir DIR]
      [--data-dir DIR] [--max N] [--chunk-size N] [--json]

Коды выхода: 0 = ок; 1 = ошибка (нет поиска / сбой).
"""
import argparse
import datetime
import glob
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import storage
import fetch_hh
import extract_skills

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SEARCH_DIR = os.path.join(ROOT, ".scratch", "vac")
RESUMES = ["R1", "R2"]
STRONG_PTS = 2
MEDIUM_PTS = 1
REMOTE_BONUS = 1
DEFAULT_CHUNK_SIZE = 25
SNIPPET_LIMIT = 1400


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


def compact_for_llm(vac, matched_skills):
    """Компактный объект для LLM-классификатора (Qwen-friendly, жёсткий лимит текста)."""
    title = vac.get("title", "")
    company = vac.get("company", "")
    exp = vac.get("exp", "")
    remote = bool(vac.get("remote"))
    snippet = " | ".join(p for p in (title, company, exp) if p)
    if remote:
        snippet += " (удалённо)"
    desc = (vac.get("description") or "").strip()
    if desc:
        snippet = (snippet + " " + desc) if snippet else desc
    return {
        "id": str(vac.get("id", "")),
        "title": title,
        "company": company,
        "salary": vac.get("salary", ""),
        "schedule": vac.get("schedule", ""),
        "api_skills": vac.get("key_skills", []),
        "pre_matched": matched_skills,
        "text_snippet": snippet[:SNIPPET_LIMIT],
    }


def load_skill_index():
    """Таксономия -> (compiled, exp_patterns). Пусто при ошибке (pre_matched = {})."""
    try:
        tax = extract_skills.load_taxonomy()
        compiled = [extract_skills.compile_skill(n, m) for n, m in tax["skills"].items()]
        exp_patterns = [re.compile(p) for p in tax.get("experience_patterns", [])]
        return compiled, exp_patterns
    except Exception:
        return [], []


def pre_matched_for(item, compiled, exp_patterns):
    """Драфт 3 слоёв по словарю (title+company+exp)."""
    if not compiled:
        return {"common": [], "key": [], "niche": []}
    text = " ".join(str(item.get(k, "")) for k in ("title", "company", "exp")).lower()
    return extract_skills.extract_from_text(text, compiled, exp_patterns)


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


def write_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def main():
    ap = argparse.ArgumentParser(description="Предфильтр поиска hh.ru (детерминированный)")
    ap.add_argument("--resume", choices=RESUMES + ["both"], default="both",
                    help="Резюме для триажа (по умолчанию оба)")
    ap.add_argument("--search-dir", default=SEARCH_DIR, help="Каталог r{N}_p*.json")
    ap.add_argument("--data-dir", default=storage.DATA_DIR)
    ap.add_argument("--max", type=int, default=0, help="Лимит fetch_queue (config triage.max_fetch_queue)")
    ap.add_argument("--chunk-size", type=int, default=DEFAULT_CHUNK_SIZE,
                    help="Размер чанка для LLM (по умолчанию 25)")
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
    compiled, exp_patterns = load_skill_index()

    summary = {}
    for resume in resumes:
        items = fetch_hh.merge_search(args.search_dir, resume)
        if not items:
            errors.append("%s: нет поисковых JSON в %s" % (resume, args.search_dir))
            summary[resume] = {"total": 0, "excluded": 0, "candidates": 0,
                               "fetch_queue": 0, "for_llm": 0, "chunks": 0,
                               "file": "", "for_llm_file": ""}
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
            write_json(path, out)
        except Exception as e:
            errors.append("%s: не удалось записать %s: %s" % (resume, path, e))
            path = ""

        # Компактные объекты для LLM + чанки
        for_llm = [compact_for_llm(c, pre_matched_for(c, compiled, exp_patterns))
                   for c in res["candidates"]]
        for_llm_path = os.path.join(args.search_dir, "for_llm_%s.json" % resume.lower())
        chunk_paths = []
        try:
            write_json(for_llm_path, for_llm)
            cs = max(1, args.chunk_size)
            for i in range(0, len(for_llm), cs):
                chunk = for_llm[i:i + cs]
                cpath = os.path.join(args.search_dir,
                                     "chunk_%s_%02d.json" % (resume.lower(), i // cs + 1))
                write_json(cpath, chunk)
                chunk_paths.append(cpath)
            # Чистим устаревшие чанки предыдущих прогонов (заменяем на пустой массив)
            stale = sorted(glob.glob(os.path.join(args.search_dir,
                                                  "chunk_%s_*.json" % resume.lower())))
            for j, spath in enumerate(stale):
                if j >= len(chunk_paths):
                    write_json(spath, [])
        except Exception as e:
            errors.append("%s: не удалось записать for_llm/чанки: %s" % (resume, e))
            for_llm_path = ""

        summary[resume] = {
            "total": len(items),
            "excluded": len(res["excluded"]),
            "candidates": len(res["candidates"]),
            "fetch_queue": len(res["fetch_queue"]),
            "for_llm": len(for_llm),
            "chunks": len(chunk_paths),
            "file": path,
            "for_llm_file": for_llm_path,
        }

    if args.json:
        print(json.dumps({"status": "error" if errors and not any(
            s["total"] for s in summary.values()) else "ok",
            "summary": summary, "errors": errors}, ensure_ascii=False))
    else:
        for r, s in summary.items():
            print("%s: всего %d, исключено %d, кандидатов %d, очередь %d, for_llm %d, чанков %d"
                  % (r, s["total"], s["excluded"], s["candidates"],
                     s["fetch_queue"], s["for_llm"], s["chunks"]))
    sys.exit(0 if any(s["total"] for s in summary.values()) or not resumes else 1)


if __name__ == "__main__":
    main()
