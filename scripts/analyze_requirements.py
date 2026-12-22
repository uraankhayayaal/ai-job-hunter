#!/usr/bin/env python3
"""Динамика требований к вакансиям: анализ лога data/vacancies_research.csv.

Читает append-only лог исследований, режет 3-слойные поля требований
(треб_общие, треб_ключевые, треб_нишевые) по «;», нормализует токены и считает:
  - частоту требований по слоям (всего и по месяцам — динамика);
  - новые требования, появившиеся в более поздних месяцах (тренды).

Использование:
  python3 scripts/analyze_requirements.py [--log PATH] [--out PATH]
  (по умолчанию лог: data/vacancies_research.csv; --out — записать markdown, иначе stdout)
"""
import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
TIERS = [("треб_общие", "общие"), ("треб_ключевые", "ключевые"), ("треб_нишевые", "нишевые")]


def tokens(field):
    out = []
    for part in (field or "").split(";"):
        t = part.strip()
        if t and t != "—":
            out.append(t.lower())
    return out


def main():
    ap = argparse.ArgumentParser(description="Анализ динамики требований (лог исследований)")
    ap.add_argument("--log", default=str(BASE / "data" / "vacancies_research.csv"))
    ap.add_argument("--out", default="")
    ap.add_argument("--json", action="store_true", help="Вывести компактный JSON-контракт {status,summary,errors} в stdout")
    args = ap.parse_args()

    try:
        rows = []
        with open(args.log, newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                rows.append(row)

        if not rows:
            if args.json:
                print(json.dumps({"status": "ok", "summary": {"events": 0, "unique_vacancies": 0, "period": {}, "tiers": {}, "monthly": {}}, "errors": []}, ensure_ascii=False))
            else:
                print("лог пуст")
            return

        overall = {label: Counter() for _, label in TIERS}
        monthly = {label: defaultdict(Counter) for _, label in TIERS}
        ids = set()
        dates = []
        for r in rows:
            ids.add(r["id"])
            dates.append(r["дата"])
            month = r["дата"][:7]
            for key, label in TIERS:
                for t in tokens(r.get(key, "")):
                    overall[label][t] += 1
                    monthly[label][month][t] += 1

        months = sorted({r["дата"][:7] for r in rows})

        L = ["# Динамика требований к вакансиям\n"]
        L.append(f"- событий исследований: {len(rows)}")
        L.append(f"- уникальных вакансий: {len(ids)}")
        L.append(f"- период: {min(dates)} … {max(dates)} (месяцы: {', '.join(months)})\n")

        for _, label in TIERS:
            L.append(f"## {label} — частота (всего)\n")
            if not overall[label]:
                L.append("- (пусто)")
            for t, c in overall[label].most_common(15):
                L.append(f"- {c}× {t}")
            L.append("")

        L.append("## Динамика по месяцам\n")
        for _, label in TIERS:
            L.append(f"### {label}\n")
            L.append("| месяц | топ требований | новые в этом месяце |")
            L.append("|---|---|---|")
            seen = set()
            for month in months:
                cnt = monthly[label].get(month)
                if not cnt:
                    continue
                top = ", ".join(t for t, _ in cnt.most_common(5))
                new = [t for t in cnt if t not in seen]
                seen.update(cnt)
                L.append(f"| {month} | {top} | {', '.join(new) if new else '—'} |")
            L.append("")

        text = "\n".join(L)
        if args.out:
            out = Path(args.out)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(text + "\n", encoding="utf-8")

        # JSON-сводка (для --json)
        monthly_summary = {}
        for _, label in TIERS:
            seen = set()
            entries = []
            for month in months:
                cnt = monthly[label].get(month)
                if not cnt:
                    continue
                top = [t for t, _ in cnt.most_common(5)]
                new = [t for t in cnt if t not in seen]
                seen.update(cnt)
                entries.append({"month": month, "top": top, "new": new})
            monthly_summary[label] = entries

        summary = {
            "events": len(rows),
            "unique_vacancies": len(ids),
            "period": {"from": min(dates), "to": max(dates), "months": months},
            "tiers": {label: [[t, c] for t, c in overall[label].most_common(15)] for _, label in TIERS},
            "monthly": monthly_summary,
        }

        if args.json:
            print(json.dumps({"status": "ok", "summary": summary, "errors": []}, ensure_ascii=False))
        elif args.out:
            print(f"сохранено: {out}")
        else:
            print(text)
    except Exception as e:
        if args.json:
            print(json.dumps({"status": "error", "summary": {}, "errors": [f"{type(e).__name__}: {e}"]}, ensure_ascii=False))
            sys.exit(1)
        raise


if __name__ == "__main__":
    main()
