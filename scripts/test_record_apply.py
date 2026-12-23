#!/usr/bin/env python3
"""Детерминированные тесты record_apply.py и guard_check.run_checks."""
import os
import shutil
import sys
import tempfile
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import guard_check
import record_apply
import storage

RESULTS = []


def check(cond, msg):
    RESULTS.append(bool(cond))
    print(("ok   " if cond else "FAIL ") + msg)


CFG = {
    "cycle": {"days": 7},
    "applications": {
        "reapply_cooldown_days": 30,
        "daily_limit": 5,
        "cycle_limit": 20,
    },
}

PROFILE = """# Профиль

## Резюме

| Резюме | Хэш |
|---|---|
| R1 | `a1b2c3d4e5f6a7b8c9d0` |
| R2 | `f0e1d2c3b4a5f6e7d8c9` |

## Исключённые компании

| Компания | employer_id | Причина | С даты |
|---|---|---|---|
| ТЕСТКОМ | 99999999 | конкурент | 2026-01-01 |
"""

T0 = date(2026, 12, 23)
T1 = T0 + timedelta(days=1)  # дата для тестов записи (T0 занят лимитом)


def setup():
    data_dir = tempfile.mkdtemp(prefix="recapp_data_")
    with open(os.path.join(data_dir, "PROFILE.md"), "w", encoding="utf-8") as f:
        f.write(PROFILE)
    storage.ensure_data_files(data_dir)
    return data_dir


def seed_app(data_dir, vid, resume, dstr, status="отправлен"):
    storage.upsert_application({
        "вакансия_id": vid, "резюме": resume, "дата": dstr,
        "компания": "TestCo", "вакансия": "Senior Go", "статус": status,
    }, data_dir)


def test_guard(data_dir):
    # исключённая компания
    g = guard_check.run_checks("9001", "ТЕСТКОМ", T0, data_dir, CFG)
    check(g["status"] == "blocked", "guard: исключённая компания блокируется")
    check("excluded_company" in g["summary"]["blocked_by"], "guard: причина excluded_company")

    # исключение по employer_id
    g = guard_check.run_checks("9001", "ТЕСТКОМ (99999999)", T0, data_dir, CFG)
    check(g["status"] == "blocked", "guard: исключение по employer_id")

    # без vid и company -> error
    g = guard_check.run_checks("", "", T0, data_dir, CFG)
    check(g["status"] == "error", "guard: нет vid/company -> error")

    # vid без company, компания неизвестна -> blocked
    g = guard_check.run_checks("9001", "", T0, data_dir, CFG)
    check(g["status"] == "blocked", "guard: vid без компании -> blocked (неизвестна)")

    # компания подтягивается из vacancies.csv
    storage.upsert_vacancy({"id": "9002", "резюме": "R1", "компания": "Ozon Tech",
                            "вакансия": "Senior Go"}, data_dir)
    g = guard_check.run_checks("9002", "", T0, data_dir, CFG)
    check(g["status"] == "ok", "guard: компания из vacancies.csv -> ok")

    # кулдаун: отклик 10 дней назад
    seed_app(data_dir, "9003", "R1", (T0 - timedelta(days=10)).isoformat())
    g = guard_check.run_checks("9003", "TestCo", T0, data_dir, CFG)
    check(g["status"] == "blocked", "guard: кулдаун блокирует повтор")
    check("cooldown" in g["summary"]["blocked_by"], "guard: причина cooldown")

    # повтор после кулдауна
    g = guard_check.run_checks("9003", "TestCo", T0 + timedelta(days=25), data_dir, CFG)
    check(g["status"] == "ok", "guard: повтор после кулдауна разрешён")

    # повтор_не_ранее имеет приоритет
    storage.upsert_vacancy({"id": "9004", "резюме": "R1",
                            "повтор_не_ранее": (T0 + timedelta(days=5)).isoformat()},
                           data_dir)
    seed_app(data_dir, "9004", "R1", (T0 - timedelta(days=40)).isoformat())
    g = guard_check.run_checks("9004", "TestCo", T0, data_dir, CFG)
    check(g["status"] == "blocked", "guard: повтор_не_ранее блокирует")

    # дневной лимит
    for i in range(5):
        seed_app(data_dir, "91%02d" % i, "R1", T0.isoformat())
    g = guard_check.run_checks("9010", "TestCo", T0, data_dir, CFG)
    check(g["status"] == "blocked", "guard: дневной лимит блокирует")
    check("daily_limit" in g["summary"]["blocked_by"], "guard: причина daily_limit")


def test_record(data_dir):
    # новый отклик: строки в обоих CSV
    res = record_apply.record("7001", "R1", "Ozon Tech", "Senior Go Developer",
                              "Go+AI", "сопроводительное", T1.isoformat(), data_dir, CFG)
    check(res["status"] == "ok", "record: статус ok")
    apps = {r["вакансия_id"]: r for r in storage.load_applications(data_dir)}
    check(apps.get("7001", {}).get("статус") == "отправлен",
          "record: строка applications со статусом отправлен")
    check(apps.get("7001", {}).get("гипотеза") == "Go+AI", "record: гипотеза записана")
    check(apps.get("7001", {}).get("кастомизация") == "сопроводительное",
          "record: кастомизация записана")
    vac = storage.find_vacancy("7001", "R1", data_dir)
    check(vac is not None and vac.get("статус") == "отклик",
          "record: строка vacancies со статусом отклик")
    check(vac.get("отклик") == T1.isoformat(), "record: дата отклика")
    check(vac.get("повтор_не_ранее") == (T1 + timedelta(days=30)).isoformat(),
          "record: повтор_не_ранее = +30 дней")

    # повторная фиксация в тот же день: блок гвардом, без дубля
    res2 = record_apply.record("7001", "R1", "Ozon Tech", "Senior Go Developer",
                               "", "", T1.isoformat(), data_dir, CFG)
    check(res2["status"] == "blocked", "record: повтор в тот же день блокируется")
    apps = [r for r in storage.load_applications(data_dir)
            if r["вакансия_id"] == "7001"]
    check(len(apps) == 1, "record: дубль строки не создан")

    # повторный отклик после кулдауна: вторая строка с новой датой
    d2 = T1 + timedelta(days=31)
    res3 = record_apply.record("7001", "R1", "Ozon Tech", "Senior Go Developer",
                               "второй заход", "", d2.isoformat(), data_dir, CFG)
    check(res3["status"] == "ok", "record: повтор после кулдауна записан")
    apps = sorted([r for r in storage.load_applications(data_dir)
                   if r["вакансия_id"] == "7001"], key=lambda r: r["дата"])
    check(len(apps) == 2, "record: две строки на повторный отклик")
    check(apps[1]["дата"] == d2.isoformat(), "record: вторая строка с новой датой")
    vac = storage.find_vacancy("7001", "R1", data_dir)
    check(vac.get("повтор_не_ранее") == (d2 + timedelta(days=30)).isoformat(),
          "record: повтор_не_ранее обновлён")

    # статус не откатывается: вакансия уже «собеседование»
    storage.upsert_vacancy({"id": "7002", "резюме": "R2", "статус": "собеседование",
                            "компания": "VK"}, data_dir)
    res4 = record_apply.record("7002", "R2", "", "", "", "", T1.isoformat(), data_dir, CFG)
    check(res4["status"] == "ok", "record: 7002 ok")
    vac = storage.find_vacancy("7002", "R2", data_dir)
    check(vac.get("статус") == "собеседование", "record: статус не откатывается")
    check(vac.get("отклик") == T1.isoformat(), "record: дата отклика установлена")
    check(vac.get("компания") == "VK", "record: компания сохранена")

    # терминальный статус не меняется
    storage.upsert_vacancy({"id": "7003", "резюме": "R1", "статус": "отсеяна_авто",
                            "компания": "X"}, data_dir)
    res5 = record_apply.record("7003", "R1", "X", "Go", "", "", T1.isoformat(), data_dir, CFG)
    check(res5["status"] == "ok", "record: 7003 ok")
    vac = storage.find_vacancy("7003", "R1", data_dir)
    check(vac.get("статус") == "отсеяна_авто", "record: терминальный статус не меняется")

    # компания/название подтягиваются из vacancies.csv
    storage.upsert_vacancy({"id": "7004", "резюме": "R2", "компания": "Yandex",
                            "вакансия": "AI Engineer"}, data_dir)
    res6 = record_apply.record("7004", "R2", "", "", "", "", T1.isoformat(), data_dir, CFG)
    check(res6["status"] == "ok", "record: 7004 ok")
    app = storage.latest_application("7004", data_dir)
    check(app.get("компания") == "Yandex", "record: компания из vacancies.csv")
    check(app.get("вакансия") == "AI Engineer", "record: название из vacancies.csv")

    # исключённая компания: блок, ничего не записано
    res7 = record_apply.record("7005", "R1", "ТЕСТКОМ", "Go", "", "",
                               T1.isoformat(), data_dir, CFG)
    check(res7["status"] == "blocked", "record: исключённая компания блокируется")
    check(storage.latest_application("7005", data_dir) is None,
          "record: ничего не записано при исключении")

    # невалидное резюме
    res8 = record_apply.record("7006", "R3", "Co", "Go", "", "",
                               T1.isoformat(), data_dir, CFG)
    check(res8["status"] == "error", "record: невалидное резюме -> error")


def main():
    data_dir = setup()
    try:
        test_guard(data_dir)
        test_record(data_dir)
        failed = [i for i, ok in enumerate(RESULTS) if not ok]
        if failed:
            print("\nFAILED: %d проверок" % len(failed))
            sys.exit(1)
        print("\nPASS: все проверки record_apply/guard_check (%d)" % len(RESULTS))
    finally:
        shutil.rmtree(data_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
