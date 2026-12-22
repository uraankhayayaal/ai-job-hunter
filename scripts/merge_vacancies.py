#!/usr/bin/env python3
"""Объединить извлечения поиска hh.ru (JSON), дедуп, флаги KNOWN из CSV.

Вход: JSON-файлы от scripts/extract_search.js: {page, resume, total, count, items:[...]}.
Группировка по резюме: по префиксу имени файла (r1_*.json → R1, r2_*.json → R2).
Выход: merged JSON {R1: [...], R2: [...]} (--out) + триаж-список в stdout.

Использование:
  python3 scripts/merge_vacancies.py .scratch/vac/r1_p1.json .scratch/vac/r1_p2.json \
      .scratch/vac/r2_p1.json .scratch/vac/r2_p2.json [--out PATH] [--csv PATH]
"""
import argparse
import csv
import json
import re
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent


def main():
    ap = argparse.ArgumentParser(description="Мерж извлечений поиска hh.ru")
    ap.add_argument("inputs", nargs="+", help="JSON-файлы от extract_search.js")
    ap.add_argument("--out", default=str(BASE / ".scratch" / "vac" / "merged.json"))
    ap.add_argument("--csv", default=str(BASE / "data" / "vacancies.csv"))
    ap.add_argument("--json", action="store_true", help="Вывести компактный JSON-контракт {status,summary,errors} в stdout")
    args = ap.parse_args()

    per_resume = {}
    out = Path(args.out)
    try:
        known = {}
        if Path(args.csv).exists():
            with open(args.csv, newline="", encoding="utf-8") as fh:
                for row in csv.DictReader(fh):
                    known.setdefault(row["id"], set()).add(row["резюме"])

        groups = {}
        for f in args.inputs:
            p = Path(f)
            with open(p, encoding="utf-8") as fh:
                d = json.load(fh)
            m = re.match(r"(r\d)", p.name.lower())
            resume = m.group(1).upper() if m else "R?"
            for it in d["items"]:
                it["src"] = p.name
                groups.setdefault(resume, []).append(it)

        merged = {}
        for resume, items in sorted(groups.items()):
            seen = {}
            for it in items:
                if it["id"] not in seen:
                    it["known"] = sorted(known.get(it["id"], set()))
                    seen[it["id"]] = it
            merged[resume] = list(seen.values())
            uniq = len(merged[resume])
            new = sum(1 for it in merged[resume] if not it["known"])
            per_resume[resume] = {"unique": uniq, "raw": len(items), "new": new, "known": uniq - new}
            if not args.json:
                print(f"{resume}: unique {uniq} (сырых {len(items)})")

        if not args.json:
            for resume, items in merged.items():
                print(f"\n===== {resume} ({len(items)}) =====")
                for i, it in enumerate(items, 1):
                    mark = "KNOWN" if it["known"] else "new"
                    rem = "remote" if it.get("remote") else ""
                    print(f'{i:3}. [{mark}] {it["id"]} | {it["title"][:60]:60} | {it["company"][:30]:30} | {rem}')

        out.parent.mkdir(parents=True, exist_ok=True)
        with open(out, "w", encoding="utf-8") as fh:
            json.dump(merged, fh, ensure_ascii=False, indent=1)
    except Exception as e:
        if args.json:
            print(json.dumps({"status": "error", "summary": {}, "errors": [f"{type(e).__name__}: {e}"]}, ensure_ascii=False))
            sys.exit(1)
        raise

    if args.json:
        summary = {
            "resumes": per_resume,
            "total_unique": sum(v["unique"] for v in per_resume.values()),
            "total_new": sum(v["new"] for v in per_resume.values()),
            "total_known": sum(v["known"] for v in per_resume.values()),
            "out": str(out),
        }
        print(json.dumps({"status": "ok", "summary": summary, "errors": []}, ensure_ascii=False))
    else:
        print(f"\nсохранено: {out}")


if __name__ == "__main__":
    main()
