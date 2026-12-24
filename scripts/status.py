#!/usr/bin/env python3
"""Компактный JSON-снимок состояния базы (read-only).

Одна команда вместо десятка grep/wc/head при старте сессии:
  python3 scripts/status.py --json

Вывод:
  {status, seen_ids_count, processed: {R1, R2}, vacancies_total,
   applications_total, by_status, active_top10_count, active_top10[:25]}

active_top10 — вакансии с топ10=да и статусом «рассматриваю»/пустым
(ещё не ушедшие в конвейер откликов).
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import storage


def main():
    ap = argparse.ArgumentParser(description="Компактный снимок состояния базы (read-only)")
    ap.add_argument("--json", action="store_true", required=True)
    ap.add_argument("--data-dir", default=storage.DATA_DIR)
    args = ap.parse_args()

    data_dir = args.data_dir
    st = storage.load_state(data_dir)
    processed = {r: len(st["processed"].get(r, [])) for r in ("R1", "R2")}
    seen_ids_count = sum(processed.values())

    vacancies = storage.load_vacancies(data_dir)
    applications = storage.load_applications(data_dir)

    by_status = {}
    for v in vacancies:
        s = (v.get("статус") or "").strip() or "(пусто)"
        by_status[s] = by_status.get(s, 0) + 1

    active_top10 = [
        {
            "id": (v.get("id") or "").strip(),
            "resume": (v.get("резюме") or "").strip(),
            "title": (v.get("вакансия") or "").strip(),
            "company": (v.get("компания") or "").strip(),
            "score": (v.get("fit_score") or "").strip(),
        }
        for v in vacancies
        if (v.get("топ10") or "").strip().lower() == "да"
        and (v.get("статус") or "").strip() in ("рассматриваю", "новая", "")
    ]

    out = {
        "status": "ok",
        "seen_ids_count": seen_ids_count,
        "processed": processed,
        "vacancies_total": len(vacancies),
        "applications_total": len(applications),
        "by_status": by_status,
        "active_top10_count": len(active_top10),
        "active_top10": active_top10[:25],
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
