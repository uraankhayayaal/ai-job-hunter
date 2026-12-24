#!/usr/bin/env python3
"""Детерминированный отбор top10 по числовому fit_score (шаг 2).

Вместо жёсткого булева флага классификатора:
  1. Сбрасывает топ10=нет для всех вакансий резюме со статусом «рассматриваю».
  2. Фильтрует «рассматриваю»: релевантность != «низкая», компания не в
     блэклисте PROFILE.md (логика storage.company_is_excluded).
  3. Сортирует по убыванию fit_score (затем по свежести даты) и ставит
     топ10=да ровно первым N записям.

Запуск:
  python3 scripts/pick_top10.py --resume R1 --top 10 --json
Коды выхода: 0 = ок.
"""
import argparse
import json
import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import storage


def pick(resume, top, data_dir):
    rows = storage.load_vacancies(data_dir)
    entries = storage.load_excluded_companies()

    # 1. сброс топ10 для рассматриваю
    for r in rows:
        if (r.get("резюме") or "").strip() != resume:
            continue
        if (r.get("статус") or "").strip() != "рассматриваю":
            continue
        if (r.get("топ10") or "").strip() == "да":
            r["топ10"] = "нет"

    # 2. кандидаты
    cands = []
    for r in rows:
        if (r.get("резюме") or "").strip() != resume:
            continue
        if (r.get("статус") or "").strip() != "рассматриваю":
            continue
        if (r.get("релевантность") or "").strip() == "низкая":
            continue
        if storage.company_is_excluded(r.get("компания"), entries):
            continue
        try:
            fs = int((r.get("fit_score") or "").strip())
        except ValueError:
            fs = 0
        d = storage.parse_date(r.get("исследовано")) \
            or storage.parse_date(r.get("найдено"))
        cands.append((fs, d or date.min, r))

    # 3. сортировка: fit_score desc, затем свежесть (дата desc)
    cands.sort(key=lambda t: (t[0], t[1]), reverse=True)

    picked = []
    for i, (fs, _d, r) in enumerate(cands):
        if i < top:
            r["топ10"] = "да"
            picked.append({
                "id": (r.get("id") or "").strip(),
                "fit_score": fs,
                "company": (r.get("компания") or "").strip(),
                "вакансия": (r.get("вакансия") or "").strip(),
            })
        else:
            r["топ10"] = "нет"

    storage.save_vacancies(rows, data_dir)
    return {"resume": resume, "top": top, "candidates": len(cands),
            "picked": len(picked), "picked_ids": [p["id"] for p in picked],
            "details": picked}


def main():
    ap = argparse.ArgumentParser(description="Отбор top10 по fit_score")
    ap.add_argument("--resume", choices=["R1", "R2", "both"], required=True)
    ap.add_argument("--top", type=int, default=10)
    ap.add_argument("--data-dir", default=storage.DATA_DIR)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    resumes = ["R1", "R2"] if args.resume == "both" else [args.resume]
    results = [pick(r, args.top, args.data_dir) for r in resumes]
    if args.json:
        out = results[0] if len(results) == 1 else results
        print(json.dumps({"status": "ok", "summary": out}, ensure_ascii=False))
    else:
        for res in results:
            print("%s: кандидатов %d, выбрано %d: %s"
                  % (res["resume"], res["candidates"], res["picked"],
                     ", ".join(res["picked_ids"])))


if __name__ == "__main__":
    main()
