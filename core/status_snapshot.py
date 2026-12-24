"""Компактный JSON-снимок состояния базы (read-only).

Одна команда вместо десятка grep/wc/head при старте сессии:
  python3 -m core.status_snapshot --json

Вывод:
  {status, seen_ids_count, processed: {R1, R2}, vacancies_total,
   applications_total, by_status, active_top10_count, active_top10[:25]}

active_top10 — вакансии с топ10=да и статусом «рассматриваю»/«новая»/пустым
(ещё не ушедшие в конвейер откликов).

Ядро — snapshot(storage): чистая функция (Storage ABC). CLI — main().
Коды выхода: 0 = ок.
"""
from __future__ import annotations

import argparse
import json
import sys

from core.storage.base import Storage
from core.workspace import Workspace


def snapshot(storage: Storage) -> dict:
    """Снимок состояния базы (read-only). Возвращает payload (dict)."""
    st = storage.load_state()
    processed = {r: len(st["processed"].get(r, [])) for r in ("R1", "R2")}
    seen_ids_count = sum(processed.values())

    vacancies = storage.load_vacancies()
    applications = storage.load_applications()

    by_status: dict[str, int] = {}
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

    return {
        "status": "ok",
        "seen_ids_count": seen_ids_count,
        "processed": processed,
        "vacancies_total": len(vacancies),
        "applications_total": len(applications),
        "by_status": by_status,
        "active_top10_count": len(active_top10),
        "active_top10": active_top10[:25],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Компактный снимок состояния базы (read-only)")
    ap.add_argument("--json", action="store_true", required=True)
    ap.add_argument("--data-dir", default=None, help="Каталог данных (по умолчанию <root>/data)")
    args = ap.parse_args(argv)

    ws = Workspace(user_id=1, data_dir=args.data_dir)
    try:
        out = snapshot(ws.storage)
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    finally:
        ws.close()


if __name__ == "__main__":
    sys.exit(main())
