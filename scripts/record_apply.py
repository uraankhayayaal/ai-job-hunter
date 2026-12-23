#!/usr/bin/env python3
"""Детерминированная фиксация отклика в CSV (после того как отклик отправлен).

Использование:
  python3 scripts/record_apply.py --vacancy-id 123456789 --resume R1 \
      [--company "..."] [--title "..."] [--hypothesis "..."] \
      [--customization "..."] [--date YYYY-MM-DD] [--data-dir data] [--json]

Порядок:
  1. guard_check.run_checks (исключённые компании, кулдаун, лимиты) —
     блок => статус "blocked", ничего не записывается, exit 1;
  2. applications.csv: строка (вакансия_id, резюме, дата) со статусом «отправлен»;
     компания/название подтягиваются из vacancies.csv, если не переданы;
  3. vacancies.csv: строка (id, резюме) — статус «отклик» (только вперёд,
     без отката с более поздних статусов), отклик=дата,
     повтор_не_ранее=дата+кулдаун (config applications.reapply_cooldown_days).

Выход (--json): {status: ok|blocked|error, guard, application, vacancy, errors}.
Exit code: 0 = записано, 1 = блок гвардом / ошибка.
"""
import argparse
import json
import os
import sys
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import guard_check
import storage


def record(vacancy_id, resume, company, title, hypothesis,
           customization, date_str, data_dir, cfg):
    """Ядро фиксации. Возвращает результат (dict), не вызывает sys.exit."""
    vacancy_id = str(vacancy_id or "").strip()
    resume = (resume or "").strip()

    if not vacancy_id:
        return {"status": "error", "errors": ["--vacancy-id is required"],
                "guard": None, "application": None, "vacancy": None}
    if resume not in ("R1", "R2"):
        return {"status": "error",
                "errors": ["--resume must be R1 or R2 (got %r)" % resume],
                "guard": None, "application": None, "vacancy": None}

    today = storage.parse_date(date_str) if date_str else date.today()
    if today is None:
        today = date.today()
    dstr = today.isoformat()

    # 1. гвард (исключённые компании, кулдаун, лимиты)
    guard = guard_check.run_checks(vacancy_id, company, today, data_dir, cfg)
    if guard["status"] != "ok":
        return {"status": "blocked", "guard": guard,
                "application": None, "vacancy": None, "errors": []}

    # компания/название из vacancies.csv, если не переданы
    if not (company or "").strip() or not (title or "").strip():
        for r in storage.load_vacancies(data_dir):
            if (r.get("id") or "").strip() == vacancy_id:
                if not (company or "").strip():
                    company = (r.get("компания") or "").strip()
                if not (title or "").strip():
                    title = (r.get("вакансия") or "").strip()
                break

    cooldown = int(cfg.get("applications", {}).get("reapply_cooldown_days", 30))

    # 2. applications.csv — строка (вакансия_id, резюме, дата)
    key_row = {"вакансия_id": vacancy_id, "резюме": resume, "дата": dstr}
    existing = None
    for r in storage.load_applications(data_dir):
        if storage.application_key(r) == storage.application_key(key_row):
            existing = r
            break
    app_row = {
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
        st = storage.advance_status((existing.get("статус") or "").strip(),
                                    "отправлен",
                                    storage.APPLICATION_STATUS_RANK,
                                    storage.TERMINAL_APPLICATION_STATUSES)
        if st:
            app_row["статус"] = st
    rows, created = storage.upsert_application(app_row, data_dir)
    app_final = None
    for r in rows:
        if storage.application_key(r) == storage.application_key(key_row):
            app_final = r
            break

    # 3. vacancies.csv — статус «отклик» (только вперёд), даты
    vac = storage.find_vacancy(vacancy_id, resume, data_dir)
    old_status = (vac.get("статус") or "").strip() if vac else ""
    new_status = storage.advance_status(
        old_status, "отклик",
        storage.VACANCY_STATUS_RANK, storage.TERMINAL_VACANCY_STATUSES)
    vac_row = {
        "id": vacancy_id,
        "резюме": resume,
        "компания": (company or "").strip(),
        "вакансия": (title or "").strip(),
        "отклик": dstr,
        "повтор_не_ранее": (today + timedelta(days=cooldown)).isoformat(),
    }
    if new_status:
        vac_row["статус"] = new_status
    vrows, vcreated = storage.upsert_vacancy(vac_row, data_dir)
    vac_final = storage.find_vacancy(vacancy_id, resume, data_dir)

    return {
        "status": "ok",
        "guard": guard,
        "application": {
            "вакансия_id": vacancy_id,
            "резюме": resume,
            "дата": dstr,
            "created": created,
            "статус": (app_final or {}).get("статус", ""),
        },
        "vacancy": {
            "id": vacancy_id,
            "резюме": resume,
            "created": vcreated,
            "old_status": old_status,
            "new_status": (vac_final or {}).get("статус", ""),
            "повтор_не_ранее": (vac_final or {}).get("повтор_не_ранее", ""),
        },
        "errors": [],
    }


def main():
    ap = argparse.ArgumentParser(
        description="Детерминированная фиксация отклика в CSV (после отправки)")
    ap.add_argument("--vacancy-id", required=True)
    ap.add_argument("--resume", required=True, choices=["R1", "R2"])
    ap.add_argument("--company", default="")
    ap.add_argument("--title", default="")
    ap.add_argument("--hypothesis", default="")
    ap.add_argument("--customization", default="")
    ap.add_argument("--date", default="",
                    help="дата отклика YYYY-MM-DD (по умолчанию сегодня)")
    ap.add_argument("--data-dir", default=storage.DATA_DIR)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    result = record(args.vacancy_id, args.resume, args.company, args.title,
                    args.hypothesis, args.customization, args.date,
                    args.data_dir, storage.load_config())

    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        if result["status"] == "ok":
            a = result["application"]
            v = result["vacancy"]
            print("record_apply: OK %s %s (%s)" % (a["вакансия_id"], a["резюме"], a["дата"]))
            print("  applications.csv: %s, статус=%s" % (
                "создана" if a["created"] else "обновлена", a["статус"]))
            print("  vacancies.csv: %s, статус %s -> %s, повтор_не_ранее=%s" % (
                "создана" if v["created"] else "обновлена",
                v["old_status"] or "-", v["new_status"], v["повтор_не_ранее"]))
        elif result["status"] == "blocked":
            print("record_apply: BLOCKED (guard)")
            for k in result["guard"]["summary"].get("blocked_by", []):
                c = result["guard"]["summary"]["checks"][k]
                print("  [FAIL] %s - %s" % (k, c.get("reason")))
        else:
            for e in result["errors"]:
                print("ERROR: %s" % e)

    sys.exit(0 if result["status"] == "ok" else 1)


if __name__ == "__main__":
    main()
