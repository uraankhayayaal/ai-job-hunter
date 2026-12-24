"""Дикт-экстракция навыков из текста вакансии -> драфт 3 слоёв требований.

Читает детали вакансий (.scratch/vac/details_*.json или --details) и по словарю
references/skills_taxonomy.json детерминированно находит навыки в тексте
(регистронезависимо, с границами слов), складывает их в слои:
  общие    — базовые для роли (git, docker, опыт N лет, ...);
  ключевые — ядро вакансии (go, python, rag, fastapi, ...);
  нишевые  — редкие специфичные (mcp, a2a, kafka, k8s, ...).

Вывод: .scratch/vac/skills_draft.json
  {generated, source, taxonomy_version, vacancies: [
      {id, resume, title, company, common: [...], key: [...], niche: [...]}
  ]}

Это ДРАФТ: LLM (@hh-scraper) уточняет/пересортирует слои в llm_triage.json,
а apply_triage фиксирует финальные значения в хранилище.

При мерже нескольких файлов дедуп по id, приоритет у НОВЫХ файлов (mtime desc)
— повторный сбор (--include-known) перезаписывает устаревшие детали.

Логика — чистые функции; CLI — main(). Коды выхода: 0 = ок, 1 = ошибка.
"""
from __future__ import annotations

import argparse
import datetime
import glob
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TAXONOMY_PATH = os.path.join(ROOT, "references", "skills_taxonomy.json")
DEFAULT_DIR = os.path.join(ROOT, ".scratch", "vac")
DEFAULT_OUT = os.path.join(DEFAULT_DIR, "skills_draft.json")

LAYER_KEYS = {"общие": "common", "ключевые": "key", "нишевые": "niche"}
BOUNDARY = r"(?<![a-zа-яё0-9])"
BOUNDARY_END = r"(?![a-zа-яё0-9])"


def load_taxonomy(path: str = TAXONOMY_PATH) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def check_taxonomy(tax: dict) -> list[str]:
    """Валидация таксономии: дубли алиасов, невалидные regex/слои."""
    errors: list[str] = []
    seen: dict[str, str] = {}
    for name, meta in tax.get("skills", {}).items():
        layer = meta.get("layer")
        if layer not in LAYER_KEYS:
            errors.append(f"{name}: неизвестный слой {layer!r}")
        for a in meta.get("aliases", []):
            a2 = a.strip().lower()
            if not a2:
                errors.append(f"{name}: пустой алиас")
                continue
            if a2 in seen and seen[a2] != name:
                errors.append(f"алиас {a2!r} у двух навыков: {seen[a2]} и {name}")
            seen[a2] = name
            try:
                re.compile(BOUNDARY + re.escape(a2) + BOUNDARY_END)
            except re.error as e:
                errors.append(f"{name}: алиас {a2!r} не компилируется: {e}")
    for p in tax.get("experience_patterns", []):
        try:
            re.compile(p)
        except re.error as e:
            errors.append(f"experience pattern не компилируется {p!r}: {e}")
    return errors


def compile_skill(name: str, meta: dict) -> tuple[str, dict, list[re.Pattern]]:
    patterns: list[re.Pattern] = []
    for a in meta.get("aliases", []):
        a2 = a.strip().lower()
        if a2:
            patterns.append(re.compile(BOUNDARY + re.escape(a2) + BOUNDARY_END))
    return name, meta, patterns


def _dedupe_phrases(phrases: list[str]) -> list[str]:
    """Убрать фразу, если она подстрока другой собранной фразы ('6 лет' в '3–6 лет')."""
    out: list[str] = []
    for p in phrases:
        if not any(p != q and p in q for q in phrases):
            out.append(p)
    return out


def extract_from_text(text: str, compiled: list, exp_patterns: list[re.Pattern]) -> dict:
    """text (lowercase) -> {common: [], key: [], niche: []} (драфт по словарю)."""
    out: dict[str, list[str]] = {"common": [], "key": [], "niche": []}
    for name, meta, patterns in compiled:
        for p in patterns:
            if p.search(text):
                out[LAYER_KEYS[meta["layer"]]].append(name)
                break
    exp: list[str] = []
    for p in exp_patterns:
        m = p.search(text)
        if m:
            phrase = re.sub(r"\s+", " ", m.group(0)).strip().lower()
            if phrase and phrase not in exp:
                exp.append(phrase)
    out["common"] += _dedupe_phrases(exp)
    return out


def load_details(paths: list[str]) -> list[dict]:
    """Список JSON-файлов деталей (новые первыми) -> объекты вакансий (дедуп по id)."""
    items: list[dict] = []
    seen: set[str] = set()
    for path in paths:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        batch = data if isinstance(data, list) else [data]
        for v in batch:
            vid = str(v.get("id") or "").strip()
            if vid and vid not in seen:
                seen.add(vid)
                items.append(v)
    return items


def vacancy_text(v: dict) -> str:
    parts = [v.get(k, "") for k in ("title", "company", "req", "resp", "offer", "cond", "skills")]
    return " ".join(str(p) for p in parts if p).lower()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Драфт 3 слоёв требований по словарю навыков")
    ap.add_argument("--dir", default=DEFAULT_DIR, help="Каталог с details_*.json")
    ap.add_argument("--details", action="append", default=[], help="Файл деталей (можно повторять)")
    ap.add_argument("--resume", default="", help="R1/R2 — подпись вывода (по умолчанию пусто)")
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--taxonomy", default=TAXONOMY_PATH)
    ap.add_argument("--check", action="store_true", help="Только валидация таксономии")
    ap.add_argument("--json", action="store_true", help="Компактный JSON-контракт в stdout")
    args = ap.parse_args(argv)

    tax = load_taxonomy(args.taxonomy)
    errors = check_taxonomy(tax)
    if args.check:
        print(json.dumps({"status": "ok" if not errors else "error",
                          "summary": {"skills": len(tax.get("skills", {})), "errors": errors},
                          "errors": errors}, ensure_ascii=False))
        return 1 if errors else 0
    if errors:
        print("ОШИБКИ ТАКСОНОМИИ:", file=sys.stderr)
        for e in errors:
            print(" -", e, file=sys.stderr)
        return 1

    if args.details:
        paths = args.details
    else:
        paths = sorted(glob.glob(os.path.join(args.dir, "details_*.json")),
                       key=lambda p: os.path.getmtime(p), reverse=True)
    if not paths:
        print(json.dumps({"status": "error", "summary": {},
                          "errors": [f"нет details_*.json в {args.dir}"]}, ensure_ascii=False))
        return 1

    compiled = [compile_skill(n, m) for n, m in tax["skills"].items()]
    exp_patterns = [re.compile(p) for p in tax.get("experience_patterns", [])]

    vacancies = []
    for v in load_details(paths):
        res = extract_from_text(vacancy_text(v), compiled, exp_patterns)
        vacancies.append({
            "id": str(v.get("id", "")),
            "resume": args.resume,
            "title": v.get("title", ""),
            "company": v.get("company", ""),
            "common": res["common"],
            "key": res["key"],
            "niche": res["niche"],
        })

    result = {
        "generated": datetime.date.today().isoformat(),
        "source": [os.path.basename(p) for p in paths],
        "taxonomy_version": tax.get("version"),
        "vacancies": vacancies,
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    summary = {
        "vacancies": len(vacancies),
        "with_key_skills": sum(1 for v in vacancies if v["key"]),
        "total_skills": sum(len(v["common"]) + len(v["key"]) + len(v["niche"]) for v in vacancies),
    }
    if args.json:
        print(json.dumps({"status": "ok", "summary": summary, "errors": []}, ensure_ascii=False))
    else:
        print(f"draft: {len(vacancies)} вакансий, {summary['with_key_skills']} "
              f"с ключевыми навыками; сохранено: {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
