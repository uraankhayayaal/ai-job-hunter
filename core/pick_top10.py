"""Детерминированный отбор top10 по числовому fit_score (шаг 2).

Вместо жёсткого булева флага классификатора:
  1. Сбрасывает топ10=нет для всех вакансий резюме со статусом «рассматриваю».
  2. Фильтрует «рассматриваю»: релевантность != «низкая», компания не в
     блэклисте PROFILE.md (core.profile.company_is_excluded).
  3. Сортирует по убыванию fit_score (затем по свежести даты) и ставит
     топ10=да ровно первым N записям.

Логика — чистая функция pick(resume, top, storage); CLI — main().
Коды выхода: 0 = ок.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date

from core.dates import parse_date
from core.profile import company_is_excluded
from core.roles import list_slots
from core.storage.base import Storage
from core.workspace import Workspace


def pick(resume: str, top: int, storage: Storage) -> dict:
    rows = storage.load_vacancies()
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
        if company_is_excluded(r.get("компания"), entries):
            continue
        try:
            fs = int((r.get("fit_score") or "").strip())
        except ValueError:
            fs = 0
        d = parse_date(r.get("исследовано")) or parse_date(r.get("найдено"))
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

    storage.save_vacancies(rows)
    return {"resume": resume, "top": top, "candidates": len(cands),
            "picked": len(picked), "picked_ids": [p["id"] for p in picked],
            "details": picked}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Отбор top10 по fit_score")
    ap.add_argument("--resume", required=True,
                    help="Слот резюме или 'both' (по умолчанию все слоты)")
    ap.add_argument("--top", type=int, default=10)
    ap.add_argument("--data-dir", default=None, help="Каталог данных (по умолчанию <root>/data)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    ws = Workspace(user_id=1, data_dir=args.data_dir)
    try:
        slots = list_slots(ws.storage.load_resumes(), ws.config)
        if args.resume == "both":
            resume_list = slots
        elif args.resume in slots:
            resume_list = [args.resume]
        else:
            print(f"Неизвестный слот резюме: {args.resume}. "
                  f"Доступны: {', '.join(slots)}", file=sys.stderr)
            return 1
        results = [pick(r, args.top, ws.storage) for r in resume_list]
        if args.json:
            out = results[0] if len(results) == 1 else results
            print(json.dumps({"status": "ok", "summary": out}, ensure_ascii=False))
        else:
            for res in results:
                print(f"{res['resume']}: кандидатов {res['candidates']}, "
                      f"выбрано {res['picked']}: {', '.join(res['picked_ids'])}")
        return 0
    finally:
        ws.close()


if __name__ == "__main__":
    sys.exit(main())
