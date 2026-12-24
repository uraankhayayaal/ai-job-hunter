#!/usr/bin/env python3
"""Детерминированные тесты core/pipeline.py (поиск → триаж → пул)."""
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import pipeline  # noqa: E402
from core.workspace import Workspace  # noqa: E402

RESULTS = []


def check(cond, msg):
    RESULTS.append(bool(cond))
    print(("ok   " if cond else "FAIL ") + msg)


CFG = {
    "triage": {
        "max_fetch_queue": 5,
        "keywords": {
            "R1": {"strong": ["ai", "ml"], "medium": ["go"]},
            "R2": {"strong": ["php"], "medium": ["backend"]},
        },
    },
}

PROFILE = """# Профиль

## Исключённые компании

| Компания | employer_id | Причина | С даты |
|---|---|---|---|
| ТЕСТКОМ | 99999999 | конкурент | 2026-01-01 |
"""

R1_ITEMS = [
    {"id": "1001", "title": "Senior Go Developer", "company": "Alpha", "remote": True},
    {"id": "1002", "title": "AI Engineer", "company": "Beta", "remote": False},
    {"id": "1003", "title": "Go Backend", "company": "ТЕСТКОМ", "remote": False},
    {"id": "1004", "title": "ML Engineer", "company": "Gamma", "remote": True},
    {"id": "1005", "title": "Android Dev", "company": "Delta", "remote": False},
    {"id": "1006", "title": "PHP Backend", "company": "Epsilon", "remote": False},
]

R2_ITEMS = [
    {"id": "2001", "title": "PHP Developer", "company": "Zeta", "remote": False},
    {"id": "2002", "title": "Backend Go", "company": "Eta", "remote": True},
]


def setup():
    data_dir = tempfile.mkdtemp(prefix="pipe_data_")
    search_dir = tempfile.mkdtemp(prefix="pipe_search_")
    with open(os.path.join(data_dir, "PROFILE.md"), "w", encoding="utf-8") as f:
        f.write(PROFILE)
    ws = Workspace(user_id=1, data_dir=data_dir)
    with open(os.path.join(search_dir, "r1_p1.json"), "w", encoding="utf-8") as f:
        json.dump({"items": R1_ITEMS}, f, ensure_ascii=False)
    with open(os.path.join(search_dir, "r2_p1.json"), "w", encoding="utf-8") as f:
        json.dump({"items": R2_ITEMS}, f, ensure_ascii=False)
    return ws, search_dir


def test_pipeline(ws, search_dir):
    result = pipeline.run(["R1", "R2"], search_dir, ws.storage, cfg=CFG)
    check(result["status"] == "ok", "pipeline: статус ok")

    r1 = result["summary"]["R1"]
    check(r1["total"] == 6, "R1: всего 6")
    check(r1["excluded"] == 1, "R1: исключено 1 (ТЕСТКОМ)")
    check(r1["candidates"] == 5, "R1: кандидатов 5")
    # 1004: ml(2)+remote(1)=3; 1001: go(1)+remote(1)=2; 1002: ai(2)=2; 1005/1006: 0
    check(r1["fetch_queue"][:3] == ["1004", "1001", "1002"],
          "R1: очередь по убыванию score (при равенстве — порядок поиска)")
    check(len(r1["fetch_queue"]) == 5, "R1: очередь = max_fetch_queue (5)")

    tf = os.path.join(search_dir, "triage_r1.json")
    check(os.path.isfile(tf), "R1: triage-файл записан")
    with open(tf, encoding="utf-8") as f:
        t = json.load(f)
    check(t["fetch_queue"] == r1["fetch_queue"], "R1: очередь в файле совпадает")
    check(r1["next"].endswith("triage_r1.json --json"), "R1: подсказка next (fetch_hh)")

    vacs = ws.storage.load_vacancies()
    by_key = {(v.get("id"), v.get("резюме")): v for v in vacs}
    check(("1001", "R1") in by_key, "R1: строка пула 1001")
    check(by_key[("1001", "R1")].get("статус") == "не просмотрена",
          "R1: 1001 статус не просмотрена")
    check(by_key[("1003", "R1")].get("статус") == "отсеяна_авто",
          "R1: 1003 статус отсеяна_авто")
    check("Исключённая компания" in by_key[("1003", "R1")].get("примечания", ""),
          "R1: 1003 примечание про исключение")
    check(r1["pool_created"] == 6, "R1: пул создано 6")
    check(r1["excluded_marked"] == 1, "R1: помечено 1 исключённая")

    state = ws.storage.load_state()
    check("1003" in state["processed"].get("R1", []), "R1: 1003 в state.processed")

    r2 = result["summary"]["R2"]
    check(r2["total"] == 2, "R2: всего 2")
    check(r2["candidates"] == 2, "R2: кандидатов 2")
    check(r2["fetch_queue"] == ["2001", "2002"],
          "R2: очередь в порядке поиска (score 2=2)")

    # идемпотентность: повторный прогон
    result2 = pipeline.run(["R1", "R2"], search_dir, ws.storage, cfg=CFG)
    check(result2["summary"]["R1"]["pool_created"] == 0, "повтор: пул создано 0")
    check(result2["summary"]["R1"]["pool_updated"] == 0, "повтор: пул обновлено 0")
    check(result2["summary"]["R1"]["excluded"] == 1, "повтор: 1003 всё ещё исключена")
    check(result2["summary"]["R1"]["excluded_marked"] == 0, "повтор: без повторной пометки")
    check(result2["summary"]["R1"]["fetch_queue"] == r1["fetch_queue"],
          "повтор: очередь стабильна (кандидаты помечаются fetch_hh, не пулом)")

    # ошибка: нет поисковых JSON
    empty_dir = tempfile.mkdtemp(prefix="pipe_empty_")
    try:
        result3 = pipeline.run(["R1"], empty_dir, ws.storage, cfg=CFG)
        check(result3["status"] == "error", "нет поиска: статус error")
        check(result3["errors"] and "R1" in result3["errors"][0],
              "нет поиска: сообщение об ошибке")
    finally:
        shutil.rmtree(empty_dir, ignore_errors=True)


def main():
    ws, search_dir = setup()
    try:
        test_pipeline(ws, search_dir)
        failed = [i for i, ok in enumerate(RESULTS) if not ok]
        if failed:
            print("\nFAILED: %d проверок" % len(failed))
            sys.exit(1)
        print("\nPASS: все проверки pipeline (%d)" % len(RESULTS))
    finally:
        shutil.rmtree(ws.data_dir_path, ignore_errors=True)
        shutil.rmtree(search_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
