#!/usr/bin/env python3
"""Детерминированные тесты triage_vacancies.py + apply_triage.py (без сети).

Создаёт временные data-dir и search-dir с фикстурами, проверяет:
  - триаж: исключение компаний/обработанных, скоринг, очередь;
  - pool-фаза: создание строк, статусы, идемпотентность, пометка state.json;
  - research-фаза: вилка/формат из деталей, статус, fit_score, append research;
  - сохранение статуса при откате (конвейер откликов не деградирует).
"""
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import storage
import triage_vacancies as tv
import apply_triage as at

PROFILE = """# Профиль
## Резюме
| Резюме | hash |
|---|---|
| R1 | h1 |
| R2 | h2 |

## Исключённые компании (не открывать, не откликаться)
| Компания | hh.ru employer ID | Причина | С даты |
|---|---|---|---|
| ТЕСТКОМ (ООО Тестовая Компания) | 99999999 | текущий работодатель | 22.12.2026 |
"""

CFG = {
    "triage": {
        "max_fetch_queue": 5,
        "keywords": {
            "R1": {"strong": ["go", "ai", "ml"], "medium": ["backend"]},
            "R2": {"strong": ["php"], "medium": []},
        },
    }
}

# (id, title, company, remote, exp)
ITEMS = [
    ("1001", "Senior Go Developer", "Ozon Tech", True, "6+"),
    ("1002", "AI Engineer LLM", "Сбер. IT", False, "3-6"),
    ("1003", "PHP Developer", "Яндекс", True, "1-3"),
    ("1004", "Go Backend", "ТЕСТКОМ (ООО Тестовая Компания)", True, "6+"),  # исключена
    ("1005", "ML Platform Go", "VK", False, "6+"),
    ("1006", "Android Kotlin", "Хиди", False, "3-6"),
    ("1007", "Go Developer", "Альфа-Банк", True, "6+"),
]


def setup():
    data_dir = tempfile.mkdtemp(prefix="triage_data_")
    search_dir = tempfile.mkdtemp(prefix="triage_search_")
    with open(os.path.join(data_dir, "PROFILE.md"), "w", encoding="utf-8") as f:
        f.write(PROFILE)
    with open(os.path.join(data_dir, "config.json"), "w", encoding="utf-8") as f:
        json.dump(CFG, f, ensure_ascii=False)
    # state: 1002 уже обработан
    storage.save_state({"version": 1, "updated": "2026-01-01",
                        "processed": {"R1": ["1002"], "R2": []}}, data_dir)
    # поисковый JSON r1_p1.json
    items = [{"id": i, "title": t, "company": c, "remote": r, "exp": e}
             for (i, t, c, r, e) in ITEMS]
    with open(os.path.join(search_dir, "r1_p1.json"), "w", encoding="utf-8") as f:
        json.dump({"page": "1", "resume": "h1", "total": str(len(items)),
                   "count": len(items), "items": items}, f, ensure_ascii=False)
    return data_dir, search_dir


def check(cond, msg):
    if not cond:
        print("FAIL: %s" % msg)
        sys.exit(1)
    print("ok: %s" % msg)


def test_triage(data_dir, search_dir):
    state = storage.load_state(data_dir)
    excl = storage.load_excluded_companies(os.path.join(data_dir, "PROFILE.md"))
    items = tv.fetch_hh.merge_search(search_dir, "R1")
    res = tv.triage_resume(items, "R1", dict(CFG), state, excl)

    excl_ids = {e["id"]: e for e in res["excluded"]}
    check("1004" in excl_ids, "исключённая компания 1004 в excluded")
    check(excl_ids["1004"].get("reason") == "excluded_company",
          "1004 reason=excluded_company")
    check("1002" in excl_ids, "обработанный 1002 в excluded")
    check(excl_ids["1002"].get("reason") == "processed", "1002 reason=processed")

    cand = {c["id"]: c for c in res["candidates"]}
    check("1004" not in cand and "1002" not in cand, "исключённые не в candidates")
    check(len(cand) == 5, "5 кандидатов")
    # скоринг: 1005 (ml+go=4) > 1001 (go+remote=3) > 1006 (0)
    check(cand["1005"]["score"] == 4, "1005 score=4 (ml+go)")
    check(cand["1001"]["score"] == 3, "1001 score=3 (go+remote)")
    check(cand["1006"]["score"] == 0, "1006 (Android) score=0")
    check("go" in cand["1001"]["matched"], "1001 матчит go")
    # очередь: топ по score, лимит max_fetch_queue=5
    check(res["fetch_queue"][0] == "1005", "первый в очереди — 1005 (топ score)")
    check(len(res["fetch_queue"]) == 5, "fetch_queue=5 (лимит)")
    print("  scores:", {k: v["score"] for k, v in sorted(cand.items())})


def test_pool(data_dir, search_dir):
    triage_path = os.path.join(search_dir, "triage_r1.json")
    state = storage.load_state(data_dir)
    excl = storage.load_excluded_companies(os.path.join(data_dir, "PROFILE.md"))
    items = tv.fetch_hh.merge_search(search_dir, "R1")
    res = tv.triage_resume(items, "R1", dict(CFG), state, excl)
    out = {"resume": "R1", "generated": "2026-01-01", "total": len(items),
           "excluded": res["excluded"], "candidates": res["candidates"],
           "fetch_queue": res["fetch_queue"]}
    with open(triage_path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)

    created, updated, marked = at.pool_phase(out, "R1", data_dir)
    check(created == 7, "pool: создано 7 строк (все новые ID)")
    check(marked == 1, "pool: 1 ID исключённой компании помечен")
    rows = storage.load_vacancies(data_dir)
    by_id = {r["id"]: r for r in rows}
    check(by_id.get("1004", {}).get("статус") == "отсеяна_авто",
          "1004 статус=отсеяна_авто")
    check("ТЕСТКОМ" in by_id.get("1004", {}).get("примечания", ""),
          "1004 примечание про исключённую компанию")
    check(by_id.get("1001", {}).get("статус") == "не просмотрена",
          "1001 статус=не просмотрена")
    check(by_id.get("1002", {}).get("статус") == "не просмотрена",
          "1002 (processed) строка пула не просмотрена")
    st = storage.load_state(data_dir)
    check("1004" in st["processed"]["R1"], "1004 в state.processed.R1")

    # идемпотентность: повторный прогон не дублирует и не деградирует
    created2, updated2, _ = at.pool_phase(out, "R1", data_dir)
    check(created2 == 0, "повторный pool: 0 создано")
    rows2 = storage.load_vacancies(data_dir)
    check(len(rows2) == len(rows), "повторный pool: число строк не выросло")
    by_id2 = {r["id"]: r for r in rows2}
    check(by_id2.get("1004", {}).get("статус") == "отсеяна_авто",
          "повторный pool: 1004 остаётся отсеяна_авто")


def test_research(data_dir, search_dir):
    details = [
        {"id": "1001", "title": "Senior Go Developer", "company": "Ozon Tech",
         "salary": "от 250 000 ₽ до 300 000 ₽", "loc": "Москва",
         "cond": "Формат работы: удалённо", "remote": True,
         "req": "", "resp": "", "offer": "", "skills": "Go, PostgreSQL"},
        {"id": "1005", "title": "ML Platform Go", "company": "VK",
         "salary": "Уровень дохода не указан", "loc": "Санкт-Петербург",
         "cond": "Формат работы: гибрид", "remote": False,
         "req": "", "resp": "", "offer": "", "skills": ""},
    ]
    dpath = os.path.join(search_dir, "details_r1_20260101_000000_1.json")
    with open(dpath, "w", encoding="utf-8") as f:
        json.dump(details, f, ensure_ascii=False)

    classified = [
        {"id": "1001", "req_common": "Go 3+", "req_key": "LLM-агенты",
         "req_niche": "MCP", "relevance": "высокая", "important": "финтех",
         "fit_score": 9},
        {"id": "1005", "req_common": "Go", "req_key": "ML",
         "req_niche": "", "relevance": "низкая", "important": "",
         "fit_score": 2},
    ]
    details_by_id = at.load_details(search_dir, "R1")
    check(set(details_by_id) == {"1001", "1005"}, "load_details: 2 детали")
    triage_by_id = {"1001": {"company": "Ozon Tech", "title": "Senior Go Developer"},
                    "1005": {"company": "VK", "title": "ML Platform Go"}}
    n = at.research_phase(classified, details_by_id, triage_by_id, "R1", data_dir)
    check(n == 2, "research: обработано 2")

    rows = {r["id"]: r for r in storage.load_vacancies(data_dir)}
    r1 = rows.get("1001", {})
    check(r1.get("вилка") == "от 250 000 ₽ до 300 000 ₽", "1001 вилка из деталей")
    check(r1.get("формат") == "удалённо (Москва)", "1001 формат=удалённо (Москва)")
    check(r1.get("статус") == "рассматриваю", "1001 статус=рассматриваю (высокая)")
    check(r1.get("fit_score") == "9", "1001 fit_score=9")
    check(r1.get("треб_ключевые") == "LLM-агенты", "1001 треб_ключевые")
    r5 = rows.get("1005", {})
    check(r5.get("вилка") == "не указана", "1005 вилка=не указана")
    check(r5.get("формат") == "гибрид (Санкт-Петербург)", "1005 формат=гибрид (СПб)")
    check(r5.get("статус") == "проанализирована", "1005 статус=проанализирована (низкая)")
    check(r5.get("fit_score") == "2", "1005 fit_score=2")

    ev = storage.load_research(data_dir)
    check(len(ev) == 2, "research_events: 2")

    # откат: 1001 уже в конвейере (отклик) — статус не должен деградировать
    storage.upsert_vacancy({"id": "1001", "резюме": "R1", "статус": "отклик"}, data_dir)
    n2 = at.research_phase(classified, details_by_id, triage_by_id, "R1", data_dir)
    rows = {r["id"]: r for r in storage.load_vacancies(data_dir)}
    check(rows.get("1001", {}).get("статус") == "отклик",
          "повторный research: 1001 сохраняет статус=отклик")
    check(n2 == 2, "повторный research: обработано 2")
    check(len(storage.load_research(data_dir)) == 4,
          "повторный research: события дописаны (append-only)")


def main():
    data_dir, search_dir = setup()
    try:
        test_triage(data_dir, search_dir)
        test_pool(data_dir, search_dir)
        test_research(data_dir, search_dir)
        print("\nOK: все проверки triage/apply_triage пройдены")
    finally:
        shutil.rmtree(data_dir, ignore_errors=True)
        shutil.rmtree(search_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
