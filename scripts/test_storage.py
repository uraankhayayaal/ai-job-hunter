#!/usr/bin/env python3
"""Тесты scripts/storage.py на временной копии данных (реальные data/ не трогаются).

Запуск: python3 scripts/test_storage.py [--json]
Exit: 0 = все тесты прошли, 1 = есть провалы.
"""
import argparse
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import storage  # noqa: E402

FAILURES = []


def check(name, cond, detail=""):
    if cond:
        print("ok   %s" % name)
    else:
        print("FAIL %s %s" % (name, detail))
        FAILURES.append(name)


PROFILE_FIXTURE = """# Профиль

## Резюме

| Резюме | Хэш |
|---|---|
| R1 | `a1b2c3d4e5f6a7b8c9d0` |
| R2 | `f0e1d2c3b4a5f6e7d8c9` |

## Исключённые компании

| Компания | employer_id | Причина | С даты |
|---|---|---|---|
| ТЕСТКОМ (ООО Тестовая Компания) | 99999999 | тестовое исключение | 2026-01-01 |
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    tmp = tempfile.mkdtemp(prefix="hh_test_")
    try:
        # --- пустая инициализация
        storage.ensure_data_files(tmp)
        check("ensure_data_files", all(os.path.exists(os.path.join(tmp, f))
              for f in ("vacancies.csv", "applications.csv", "vacancies_research.csv")))

        # --- vacancies: upsert создаёт и обновляет
        rows, created = storage.upsert_vacancy(
            {"id": "111", "резюме": "R1", "компания": "А", "вакансия": "Dev", "статус": "не просмотрена"}, tmp)
        check("upsert_create", created and len(rows) == 1)
        rows, created = storage.upsert_vacancy(
            {"id": "111", "резюме": "R1", "статус": "проанализирована", "релевантность": "высокая"}, tmp)
        check("upsert_update", not created and len(rows) == 1)
        r = storage.find_vacancy("111", "R1", tmp)
        check("upsert_fields", r["статус"] == "проанализирована" and r["релевантность"] == "высокая"
              and r["компания"] == "А")
        # пустое значение не затирает
        storage.upsert_vacancy({"id": "111", "резюме": "R1", "компания": ""}, tmp)
        check("upsert_no_clobber", storage.find_vacancy("111", "R1", tmp)["компания"] == "А")
        # разные резюме — разные строки
        storage.upsert_vacancy({"id": "111", "резюме": "R2", "компания": "А"}, tmp)
        check("key_id_resume", len(storage.load_vacancies(tmp)) == 2)

        # --- applications
        _, created = storage.upsert_application(
            {"вакансия_id": "111", "резюме": "R1", "дата": "2026-12-01", "статус": "отправлен"}, tmp)
        check("app_create", created)
        _, created = storage.upsert_application(
            {"вакансия_id": "111", "резюме": "R1", "дата": "2026-12-01", "статус": "просмотрен"}, tmp)
        check("app_update", not created)
        la = storage.latest_application("111", tmp)
        check("app_latest", la["статус"] == "просмотрен")
        storage.upsert_application(
            {"вакансия_id": "111", "резюме": "R1", "дата": "2026-12-05", "статус": "приглашение"}, tmp)
        check("app_latest_date", storage.latest_application("111", tmp)["статус"] == "приглашение")

        # --- research append-only
        storage.append_research_event(
            {"дата": "2026-12-01", "id": "111", "резюме": "R1", "треб_общие": "Go; опыт", "релевантность": "высокая"}, tmp)
        storage.append_research_event(
            {"дата": "2026-12-02", "id": "222", "резюме": "R1", "треб_общие": "Python", "релевантность": "средняя"}, tmp)
        check("research_append", len(storage.load_research(tmp)) == 2)

        # --- state.json
        st = storage.mark_processed("R1", ["111", "222"], tmp)
        check("state_mark", st["processed"]["R1"] == ["111", "222"])
        st = storage.mark_processed("R1", ["222", "333"], tmp)
        check("state_dedup", st["processed"]["R1"] == ["111", "222", "333"])
        check("state_resumes", st["processed"]["R2"] == [])

        # --- даты
        check("date_iso", storage.parse_date("2026-12-01").isoformat() == "2026-12-01")
        check("date_ru", storage.parse_date("01.12.2026") is not None)
        check("date_bad", storage.parse_date("нет даты") is None)
        check("add_days", storage.add_days("2026-12-01", 30) == "2026-12-31")

        # --- PROFILE.md: фикстура исключённых компаний и хэшей (read-only)
        prof = os.path.join(tmp, "PROFILE.md")
        with open(prof, "w", encoding="utf-8") as f:
            f.write(PROFILE_FIXTURE)
        excl = storage.load_excluded_companies(prof)
        check("excluded_loaded", len(excl) == 1)
        hit = storage.company_is_excluded("ТЕСТКОМ (ООО Тестовая Компания)", excl)
        check("excluded_match", hit is not None)
        miss = storage.company_is_excluded("ООО Совсем Другая Компания", excl)
        check("excluded_nomatch", miss is None)
        hashes = storage.load_resume_hashes(prof)
        check("hashes", set(hashes) == {"R1", "R2"} and all(len(v) >= 20 for v in hashes.values()))

        # --- атомарная запись
        p = os.path.join(tmp, "atomic.csv")
        storage.atomic_write(p, "a\n")
        check("atomic_write", open(p, encoding="utf-8").read() == "a\n")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    if args.json:
        print(json.dumps({"status": "ok" if not FAILURES else "error",
                          "summary": {"failed": FAILURES}, "errors": FAILURES}, ensure_ascii=False))
    elif FAILURES:
        print("ПРОВАЛЫ: %s" % ", ".join(FAILURES))
    else:
        print("все тесты прошли")
    sys.exit(1 if FAILURES else 0)


if __name__ == "__main__":
    main()
