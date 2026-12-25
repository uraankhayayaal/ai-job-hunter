"""Детерминированный предфильтр результатов поиска (шаг 2, до сбора деталей).

Для каждого резюме (R1/R2):
  1. мерж + дедуп по id (порядок страниц) — merge_search (r{N}_p*.json);
  2. исключение: компании из «Исключённые компании» (PROFILE) и уже обработанные
     ID (state processed[resume]) — в блок excluded;
  3. остальные — кандидаты; скоринг по ключевым словам config triage.keywords
     (strong=2, medium=1, word-boundary, case-insensitive) + бонус remote=+1;
  4. очередь сбора fetch_queue = топ max_fetch_queue по убыванию score
     (при равенстве — исходный порядок поиска);
  5. компактные объекты для LLM-классификатора (for_llm_{resume}.json) + чанки,
     у каждого кандидата pre_matched — драфт 3 слоёв навыков (extract_skills).

Ядро — triage_resume(...): чистая функция (items/cfg/state/excluded — параметры).
CLI — main(). Read-only по данным (не меняет CSV/state) — запись делает
apply_triage. Коды выхода: 0 = ок; 1 = ошибка (нет поиска / сбой).
"""
from __future__ import annotations

import argparse
import datetime
import glob
import json
import os
import re
import sys

from core.extract_skills import compile_skill, extract_from_text, load_taxonomy
from core.profile import company_is_excluded
from core.roles import list_slots, resolve_keywords
from core.workspace import Workspace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SEARCH_DIR = os.path.join(ROOT, ".scratch", "vac")
STRONG_PTS = 2
MEDIUM_PTS = 1
REMOTE_BONUS = 1
DEFAULT_CHUNK_SIZE = 25
SNIPPET_LIMIT = 1400
SEARCH_FILE_RE = re.compile(r"^([a-z0-9]+)_p(\d+)\.json$")


def _kw_regex(kw: str) -> re.Pattern:
    return re.compile(r"\b" + re.escape(kw.lower()) + r"\b", re.IGNORECASE)


def score_item(item: dict, keywords: dict) -> tuple[int, list[str]]:
    """Скоринг вакансии по ключевым словам config (title + company)."""
    text = f"{item.get('title', '')} {item.get('company', '')}"
    score, matched = 0, []
    for tier, pts in (("strong", STRONG_PTS), ("medium", MEDIUM_PTS)):
        for kw in keywords.get(tier, []):
            if _kw_regex(kw).search(text):
                score += pts
                matched.append(kw)
    if item.get("remote"):
        score += REMOTE_BONUS
    return score, matched


def compact_for_llm(vac: dict, matched_skills: dict) -> dict:
    """Компактный объект для LLM-классификатора (жёсткий лимит текста)."""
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


def load_skill_index() -> tuple[list, list]:
    """Таксономия -> (compiled, exp_patterns). Пусто при ошибке (pre_matched = {})."""
    try:
        tax = load_taxonomy()
        compiled = [compile_skill(n, m) for n, m in tax["skills"].items()]
        exp_patterns = [re.compile(p) for p in tax.get("experience_patterns", [])]
        return compiled, exp_patterns
    except Exception:
        return [], []


def pre_matched_for(item: dict, compiled: list, exp_patterns: list) -> dict:
    """Драфт 3 слоёв по словарю (title+company+exp)."""
    if not compiled:
        return {"common": [], "key": [], "niche": []}
    text = " ".join(str(item.get(k, "")) for k in ("title", "company", "exp")).lower()
    return extract_from_text(text, compiled, exp_patterns)


def merge_search(search_dir: str, resume: str) -> list[dict]:
    """Мерж {slot}_p*.json (порядок страниц, дедуп по id) -> список items.

    Префикс имени файла — слот резюме (r1 -> R1, backend -> backend),
    сравнение case-insensitive.
    """
    files: list[tuple[int, str]] = []
    if os.path.isdir(search_dir):
        for name in os.listdir(search_dir):
            m = SEARCH_FILE_RE.match(name)
            if m and m.group(1).lower() == resume.lower():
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


def triage_resume(
    items: list[dict],
    resume: str,
    cfg: dict,
    state: dict,
    excluded_entries: list[dict],
    resumes: dict | None = None,
) -> dict:
    """Триаж одного резюме: excluded / candidates / fetch_queue.

    Ключевые слова — resolve_keywords (явные слова слота иначе дефолты роли).
    """
    keywords = resolve_keywords(resume, resumes or {}, cfg)
    max_q = int(cfg.get("triage", {}).get("max_fetch_queue", 50))
    processed = set(state.get("processed", {}).get(resume, []))

    excluded: list[dict] = []
    candidates: list[dict] = []
    seen: set[str] = set()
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
            "source": it.get("source", ""),
            "url": it.get("url", ""),
        }
        hit = company_is_excluded(it.get("company", ""), excluded_entries)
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


def write_json(path: str, obj: object) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Предфильтр поиска hh.ru (детерминированный)")
    ap.add_argument("--resume", default="both",
                    help="Слот резюме или 'both' (по умолчанию все слоты)")
    ap.add_argument("--search-dir", default=SEARCH_DIR, help="Каталог r{N}_p*.json")
    ap.add_argument("--data-dir", default=None, help="Каталог данных (по умолчанию <root>/data)")
    ap.add_argument("--max", type=int, default=0,
                    help="Лимит fetch_queue (config triage.max_fetch_queue)")
    ap.add_argument("--chunk-size", type=int, default=DEFAULT_CHUNK_SIZE,
                    help="Размер чанка для LLM (по умолчанию 25)")
    ap.add_argument("--json", action="store_true", help="Компактный JSON-контракт в stdout")
    args = ap.parse_args(argv)

    ws = Workspace(user_id=1, data_dir=args.data_dir)
    try:
        cfg = ws.config
        if args.max > 0:
            cfg.setdefault("triage", {})["max_fetch_queue"] = args.max

        errors: list[str] = []
        state = ws.storage.load_state()
        excluded_entries = ws.storage.load_excluded_companies()
        resumes_data = ws.storage.load_resumes()
        slots = list_slots(resumes_data, cfg)
        if args.resume == "both":
            resume_list = slots
        elif args.resume in slots:
            resume_list = [args.resume]
        else:
            print(f"Неизвестный слот резюме: {args.resume}. "
                  f"Доступны: {', '.join(slots)}", file=sys.stderr)
            return 1
        compiled, exp_patterns = load_skill_index()

        summary: dict[str, dict] = {}
        for resume in resume_list:
            items = merge_search(args.search_dir, resume)
            if not items:
                errors.append(f"{resume}: нет поисковых JSON в {args.search_dir}")
                summary[resume] = {"total": 0, "excluded": 0, "candidates": 0,
                                   "fetch_queue": 0, "for_llm": 0, "chunks": 0,
                                   "file": "", "for_llm_file": ""}
                continue
            res = triage_resume(items, resume, cfg, state, excluded_entries, resumes_data)
            out = {
                "resume": resume,
                "generated": datetime.date.today().isoformat(),
                "total": len(items),
                "excluded": res["excluded"],
                "candidates": res["candidates"],
                "fetch_queue": res["fetch_queue"],
            }
            path = os.path.join(args.search_dir, f"triage_{resume.lower()}.json")
            try:
                write_json(path, out)
            except Exception as e:
                errors.append(f"{resume}: не удалось записать {path}: {e}")
                path = ""

            # Компактные объекты для LLM + чанки
            for_llm = [compact_for_llm(c, pre_matched_for(c, compiled, exp_patterns))
                       for c in res["candidates"]]
            for_llm_path = os.path.join(args.search_dir, f"for_llm_{resume.lower()}.json")
            chunk_paths: list[str] = []
            try:
                write_json(for_llm_path, for_llm)
                cs = max(1, args.chunk_size)
                for i in range(0, len(for_llm), cs):
                    chunk = for_llm[i:i + cs]
                    cpath = os.path.join(args.search_dir,
                                         f"chunk_{resume.lower()}_{i // cs + 1:02d}.json")
                    write_json(cpath, chunk)
                    chunk_paths.append(cpath)
                # Чистим устаревшие чанки предыдущих прогонов (заменяем на пустой массив)
                stale = sorted(glob.glob(os.path.join(args.search_dir,
                                                      f"chunk_{resume.lower()}_*.json")))
                for j, spath in enumerate(stale):
                    if j >= len(chunk_paths):
                        write_json(spath, [])
            except Exception as e:
                errors.append(f"{resume}: не удалось записать for_llm/чанки: {e}")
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
                print(f"{r}: всего {s['total']}, исключено {s['excluded']}, "
                      f"кандидатов {s['candidates']}, очередь {s['fetch_queue']}, "
                      f"for_llm {s['for_llm']}, чанков {s['chunks']}")
        return 0 if any(s["total"] for s in summary.values()) else 1
    finally:
        ws.close()


if __name__ == "__main__":
    sys.exit(main())
