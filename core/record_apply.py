"""Детерминированная фиксация отклика в БД (после того как отклик отправлен).

Порядок:
  1. guard_check.run_checks (исключённые компании, кулдаун, лимиты) —
     блок => статус "blocked", ничего не записывается;
  2. applications: строка (вакансия_id, резюме, дата) со статусом «отправлен»;
     компания/название подтягиваются из vacancies, если не переданы;
  3. vacancies: строка (id, резюме) — статус «отклик» (только вперёд,
     без отката с более поздних статусов), отклик=дата,
     повтор_не_ранее=дата+кулдаун (config applications.reapply_cooldown_days).

Ядро — record(...): чистая функция (Storage ABC), не вызывает sys.exit.
CLI — main(). Коды выхода: 0 = записано, 1 = блок гвардом / ошибка.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, timedelta

from core.dates import parse_date
from core.guard_check import run_checks
from core.models import DEFAULT_SOURCE, application_key
from core.status import (
    APPLICATION_STATUS_RANK,
    TERMINAL_APPLICATION_STATUSES,
    TERMINAL_VACANCY_STATUSES,
    VACANCY_STATUS_RANK,
    advance_status,
)
from core.storage.base import Storage
from core.workspace import Workspace


def record(
    vacancy_id: str | None,
    resume: str | None,
    company: str | None,
    title: str | None,
    hypothesis: str | None,
    customization: str | None,
    date_str: str | None,
    storage: Storage,
    cfg: dict,
    source: str = DEFAULT_SOURCE,
) -> dict:
    """Ядро фиксации. Возвращает результат (dict), не вызывает sys.exit.

    `source` — источник вакансии (ключ (source, id)); гвард и поиск строки
    вакансии учитывают источник."""
    vacancy_id = str(vacancy_id or "").strip()
    resume = (resume or "").strip()
    source = (source or DEFAULT_SOURCE).strip() or DEFAULT_SOURCE

    if not vacancy_id:
        return {"status": "error", "errors": ["--vacancy-id is required"],
                "guard": None, "application": None, "vacancy": None}
    if resume not in ("R1", "R2"):
        return {"status": "error",
                "errors": [f"--resume must be R1 or R2 (got {resume!r})"],
                "guard": None, "application": None, "vacancy": None}

    today = parse_date(date_str) if date_str else date.today()
    if today is None:
        today = date.today()
    dstr = today.isoformat()

    # 1. гвард (исключённые компании, кулдаун, лимиты)
    guard = run_checks(vacancy_id, company, today, storage, cfg, source=source)
    if guard["status"] != "ok":
        return {"status": "blocked", "guard": guard,
                "application": None, "vacancy": None, "errors": []}

    # компания/название из vacancies, если не переданы
    if not (company or "").strip() or not (title or "").strip():
        for r in storage.load_vacancies():
            same_source = (r.get("source") or DEFAULT_SOURCE).strip() == source
            if (r.get("id") or "").strip() == vacancy_id and same_source:
                if not (company or "").strip():
                    company = (r.get("компания") or "").strip()
                if not (title or "").strip():
                    title = (r.get("вакансия") or "").strip()
                break

    cooldown = int(cfg.get("applications", {}).get("reapply_cooldown_days", 30))

    # 2. applications — строка (source, вакансия_id, резюме, дата)
    key_row = {"source": source, "вакансия_id": vacancy_id,
               "резюме": resume, "дата": dstr}
    existing: dict | None = None
    for r in storage.load_applications():
        if application_key(r) == application_key(key_row):
            existing = r
            break
    app_row: dict = {
        "source": source,
        "вакансия_id": vacancy_id,
        "резюме": resume,
        "дата": dstr,
        "компания": (company or "").strip(),
        "вакансия": (title or "").strip(),
        "гипотеза": (hypothesis or "").strip(),
        "кастомизация": (customization or "").strip(),
    }
    if existing is None:
        app_row["статус"] = "отправлен"
    else:
        # повторная фиксация в тот же день: статус не откатывается
        st = advance_status((existing.get("статус") or "").strip(),
                            "отправлен",
                            APPLICATION_STATUS_RANK,
                            TERMINAL_APPLICATION_STATUSES)
        if st:
            app_row["статус"] = st
    rows, created = storage.upsert_application(app_row)
    app_final: dict | None = None
    for r in rows:
        if application_key(r) == application_key(key_row):
            app_final = r
            break

    # 3. vacancies — статус «отклик» (только вперёд), даты
    vac = storage.find_vacancy(vacancy_id, resume, source)
    old_status = (vac.get("статус") or "").strip() if vac else ""
    new_status = advance_status(
        old_status, "отклик",
        VACANCY_STATUS_RANK, TERMINAL_VACANCY_STATUSES)
    vac_row: dict = {
        "source": source,
        "id": vacancy_id,
        "резюме": resume,
        "компания": (company or "").strip(),
        "вакансия": (title or "").strip(),
        "отклик": dstr,
        "повтор_не_ранее": (today + timedelta(days=cooldown)).isoformat(),
    }
    if new_status:
        vac_row["статус"] = new_status
    vrows, vcreated = storage.upsert_vacancy(vac_row)
    vac_final = storage.find_vacancy(vacancy_id, resume)

    return {
        "status": "ok",
        "guard": guard,
        "application": {
            "source": source,
            "вакансия_id": vacancy_id,
            "резюме": resume,
            "дата": dstr,
            "created": created,
            "статус": (app_final or {}).get("статус", ""),
        },
        "vacancy": {
            "source": source,
            "id": vacancy_id,
            "резюме": resume,
            "created": vcreated,
            "old_status": old_status,
            "new_status": (vac_final or {}).get("статус", ""),
            "повтор_не_ранее": (vac_final or {}).get("повтор_не_ранее", ""),
        },
        "errors": [],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Детерминированная фиксация отклика в БД (после отправки)")
    ap.add_argument("--vacancy-id", required=True)
    ap.add_argument("--resume", required=True, choices=["R1", "R2"])
    ap.add_argument("--company", default="")
    ap.add_argument("--title", default="")
    ap.add_argument("--hypothesis", default="")
    ap.add_argument("--customization", default="")
    ap.add_argument("--date", default="",
                    help="дата отклика YYYY-MM-DD (по умолчанию сегодня)")
    ap.add_argument("--source", default=DEFAULT_SOURCE,
                    help="источник вакансии (по умолчанию hh)")
    ap.add_argument("--data-dir", default=None, help="Каталог данных (по умолчанию <root>/data)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    ws = Workspace(user_id=1, data_dir=args.data_dir)
    try:
        result = record(args.vacancy_id, args.resume, args.company, args.title,
                        args.hypothesis, args.customization, args.date,
                        ws.storage, ws.config, source=args.source)

        if args.json:
            print(json.dumps(result, ensure_ascii=False))
        else:
            if result["status"] == "ok":
                a = result["application"]
                v = result["vacancy"]
                print(f"record_apply: OK {a['вакансия_id']} {a['резюме']} ({a['дата']})")
                print(f"  applications: {'создана' if a['created'] else 'обновлена'}, "
                      f"статус={a['статус']}")
                print(f"  vacancies: {'создана' if v['created'] else 'обновлена'}, "
                      f"статус {v['old_status'] or '-'} -> {v['new_status']}, "
                      f"повтор_не_ранее={v['повтор_не_ранее']}")
            elif result["status"] == "blocked":
                print("record_apply: BLOCKED (guard)")
                for k in result["guard"]["summary"].get("blocked_by", []):
                    c = result["guard"]["summary"]["checks"][k]
                    print(f"  [FAIL] {k} - {c.get('reason')}")
            else:
                for e in result["errors"]:
                    print(f"ERROR: {e}")

        return 0 if result["status"] == "ok" else 1
    finally:
        ws.close()


if __name__ == "__main__":
    sys.exit(main())
