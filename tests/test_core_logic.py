"""Тесты логики core-модулей (порты legacy-скриптов, фаза B).

merge_classified / extract_skills — чистые функции (tmp_path, без БД).
known_check / pick_top10 — через Storage (CSV на tmp_path; SQL опционально).
"""
from __future__ import annotations

import datetime as dt
import json
import re
from datetime import date

from core import (
    analyze_requirements,
    apply_triage,
    extract_skills,
    guard_check,
    known_check,
    merge_classified,
    pick_top10,
    record_apply,
    score_resume,
    stats,
    sync_negotiations,
    triage_vacancies,
)

# =================================================================== merge_classified

def test_merge_dedup_first_wins():
    merged, skipped = merge_classified.merge([
        ("a.json", [{"id": "1", "fit_score": 5, "relevance": "высокая"}]),
        ("b.json", [{"id": "1", "fit_score": 9}, {"id": "2", "fit_score": 3}]),
    ])
    assert [m["id"] for m in merged] == ["1", "2"]
    # first wins: fit_score из a.json
    assert merged[0]["fit_score"] == "5"
    assert skipped == []


def test_merge_validates_fit_score():
    merged, skipped = merge_classified.merge([
        ("a.json", [
            {"id": "1", "fit_score": 0},    # вне 1..10
            {"id": "2", "fit_score": 11},   # вне 1..10
            {"id": "3", "fit_score": "7"},  # строка-целое — ок
            {"id": "4"},                    # нет fit_score — ок
        ]),
    ])
    assert [m["id"] for m in merged] == ["3", "4"]
    assert {s["id"] for s in skipped} == {"1", "2"}


def test_merge_missing_id_skipped():
    merged, skipped = merge_classified.merge([
        ("a.json", [{"fit_score": 5}, {"id": "x", "fit_score": 5}]),
    ])
    assert [m["id"] for m in merged] == ["x"]
    assert len(skipped) == 1
    assert "нет id" in skipped[0]["reason"]


def test_collect_files_dedup_sorted(tmp_path):
    p1 = tmp_path / "b.json"
    p2 = tmp_path / "a.json"
    p1.write_text("[]", encoding="utf-8")
    p2.write_text("[]", encoding="utf-8")
    files = merge_classified.collect_files([str(p1), str(p2)], "")
    # дедуп + сортировка по имени: a.json первым
    assert [f.rsplit("/", 1)[-1] for f in files] == ["a.json", "b.json"]


def test_load_files_file_error(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{не json", encoding="utf-8")
    datasets, errors = merge_classified.load_files([str(bad)])
    assert datasets == []
    assert len(errors) == 1


def test_merge_main_end_to_end(tmp_path, capsys):
    part = tmp_path / "part.json"
    part.write_text(json.dumps([
        {"id": "1", "fit_score": 8, "req_common": "go"},
        {"id": "2", "fit_score": 4},
    ]), encoding="utf-8")
    out = tmp_path / "out.json"
    rc = merge_classified.main([str(part), "--out", str(out), "--json"])
    assert rc == 0
    captured = json.loads(capsys.readouterr().out)
    assert captured["status"] == "ok"
    assert captured["summary"]["merged"] == 2
    data = json.loads(out.read_text(encoding="utf-8"))
    assert [d["id"] for d in data] == ["1", "2"]


# =================================================================== known_check

def test_ids_from_file(tmp_path):
    f = tmp_path / "r1_p1.json"
    f.write_text(json.dumps({"items": [{"id": "1"}, {"id": "2"}, {"id": ""}]}),
                 encoding="utf-8")
    assert known_check.ids_from_file(str(f)) == ["1", "2"]


def test_known_check_stop(csv_storage):
    csv_storage.mark_processed("R1", ["1", "2", "3", "4", "5"])
    res = known_check.check("R1", ["1", "2", "3", "9", "8"], csv_storage, threshold=3)
    assert res["total"] == 5
    assert res["known"] == 3
    assert res["unknown"] == 2
    assert res["stop"] is True


def test_known_check_continue(csv_storage):
    csv_storage.mark_processed("R1", ["1"])
    res = known_check.check("R1", ["1", "2", "3"], csv_storage, threshold=3)
    assert res["known"] == 1
    assert res["stop"] is False


def test_known_check_dedup(csv_storage):
    csv_storage.mark_processed("R1", ["1"])
    res = known_check.check("R1", ["1", "1", "1"], csv_storage, threshold=1)
    assert res["total"] == 1
    assert res["known"] == 1
    assert res["stop"] is True


# =================================================================== pick_top10

def _mk(csv_storage, vid, fs, rel="высокая", company="ACME", date="2026-12-01"):
    csv_storage.upsert_vacancy({
        "id": vid, "резюме": "R1", "статус": "рассматриваю",
        "релевантность": rel, "fit_score": fs, "компания": company,
        "исследовано": date,
    })


def test_pick_top10_assigns(csv_storage):
    _mk(csv_storage, "1", "9", date="2026-12-01")
    _mk(csv_storage, "2", "5", date="2026-12-02")
    _mk(csv_storage, "3", "7", date="2026-12-03")
    res = pick_top10.pick("R1", 2, csv_storage)
    assert res["candidates"] == 3
    assert res["picked"] == 2
    assert res["picked_ids"] == ["1", "3"]  # fit_score desc
    rows = {r["id"]: r for r in csv_storage.load_vacancies()}
    assert rows["1"]["топ10"] == "да"
    assert rows["3"]["топ10"] == "да"
    assert rows["2"]["топ10"] == "нет"


def test_pick_top10_freshness_tiebreak(csv_storage):
    # одинаковый fit_score -> свежее (больше дата) первым
    _mk(csv_storage, "old", "7", date="2026-11-01")
    _mk(csv_storage, "new", "7", date="2026-12-01")
    res = pick_top10.pick("R1", 1, csv_storage)
    assert res["picked_ids"] == ["new"]


def test_pick_top10_excludes_low_relevance(csv_storage):
    _mk(csv_storage, "1", "9", rel="низкая")
    _mk(csv_storage, "2", "5", rel="высокая")
    res = pick_top10.pick("R1", 5, csv_storage)
    assert res["candidates"] == 1
    assert res["picked_ids"] == ["2"]


def test_pick_top10_only_rassmatrivayyu(csv_storage):
    # не «рассматриваю» — не кандидат
    csv_storage.upsert_vacancy({
        "id": "1", "резюме": "R1", "статус": "отклик",
        "релевантность": "высокая", "fit_score": "9",
    })
    _mk(csv_storage, "2", "5")
    res = pick_top10.pick("R1", 5, csv_storage)
    assert res["candidates"] == 1
    assert res["picked_ids"] == ["2"]


def test_pick_top10_resets_stale_top10(csv_storage):
    # у «рассматриваю» со старым топ10=да сбрасывается, если не вошёл в топ
    csv_storage.upsert_vacancy({
        "id": "1", "резюме": "R1", "статус": "рассматриваю",
        "релевантность": "высокая", "fit_score": "2", "топ10": "да",
    })
    _mk(csv_storage, "2", "9")
    res = pick_top10.pick("R1", 1, csv_storage)
    assert res["picked_ids"] == ["2"]
    rows = {r["id"]: r for r in csv_storage.load_vacancies()}
    assert rows["1"]["топ10"] == "нет"


def test_pick_top10_blacklist(csv_storage, csv_ws):
    (csv_ws.data_dir_path / "PROFILE.md").write_text(
        "# Профиль\n\n## Исключённые компании\n\n| Компания | ID | Причина | С даты |\n"
        "|---|---|---|---|\n| BAD Corp | 999 | тест | 2026-01-01 |\n",
        encoding="utf-8",
    )
    _mk(csv_storage, "1", "9", company="BAD Corp")
    _mk(csv_storage, "2", "5", company="GOOD Corp")
    res = pick_top10.pick("R1", 5, csv_storage)
    assert res["candidates"] == 1
    assert res["picked_ids"] == ["2"]


# =================================================================== extract_skills

def test_extract_from_text():
    tax = extract_skills.load_taxonomy()
    compiled = [extract_skills.compile_skill(n, m) for n, m in tax["skills"].items()]
    exp = [re.compile(p) for p in tax.get("experience_patterns", [])]
    res = extract_skills.extract_from_text("go backend python docker", compiled, exp)
    # Go и Python — ключевые; Docker — общий (базовый слой)
    assert "Go" in res["key"]
    assert "Python" in res["key"]
    assert "Docker" in res["common"]


def test_check_taxonomy_valid():
    tax = extract_skills.load_taxonomy()
    assert extract_skills.check_taxonomy(tax) == []


def test_check_taxonomy_invalid_layer():
    errors = extract_skills.check_taxonomy(
        {"skills": {"x": {"layer": "неизвестный", "aliases": ["x"]}}}
    )
    assert any("неизвестный слой" in e for e in errors)


def test_check_taxonomy_duplicate_alias():
    errors = extract_skills.check_taxonomy({
        "skills": {
            "a": {"layer": "ключевые", "aliases": ["dup"]},
            "b": {"layer": "нишевые", "aliases": ["dup"]},
        },
    })
    assert any("у двух навыков" in e for e in errors)


def test_extract_main_check(capsys):
    # --check на реальной таксономии (валидна) -> exit 0
    rc = extract_skills.main(["--check", "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "ok"
    assert out["summary"]["skills"] > 0


def test_vacancy_text_lower():
    v = {"title": "Go Dev", "company": "ACME", "req": "Python"}
    assert extract_skills.vacancy_text(v) == "go dev acme python"


# =================================================================== guard_check

CFG = {"applications": {"reapply_cooldown_days": 30}, "cycle": {"days": 7}}
TODAY = date(2026, 12, 24)
PROFILE_EXCL = (
    "# Профиль\n\n## Исключённые компании\n\n"
    "| Компания | Employer ID | Причина | С |\n|---|---|---|---|\n"
    "| BadCo | 12345 | тест | 2026-01-01 |\n"
)


def _vac(id_, company, rnb=""):
    return {"id": id_, "резюме": "R1", "компания": company,
            "повтор_не_ранее": rnb, "статус": "не просмотрена"}


def _app(vid, d, resume="R1"):
    return {"вакансия_id": vid, "резюме": resume, "дата": d, "статус": "отправлен"}


def _profile(ws, text):
    (ws.data_dir_path / "PROFILE.md").write_text(text, encoding="utf-8")


def test_guard_ok(csv_storage):
    csv_storage.save_vacancies([_vac("100", "GoodCo")])
    p = guard_check.run_checks("100", "GoodCo", TODAY, csv_storage, CFG)
    assert p["status"] == "ok"
    assert p["summary"]["blocked_by"] == []


def test_guard_excluded_company(csv_ws, csv_storage):
    _profile(csv_ws, PROFILE_EXCL)
    csv_storage.save_vacancies([_vac("100", "BadCo")])
    p = guard_check.run_checks("100", "BadCo", TODAY, csv_storage, CFG)
    assert p["status"] == "blocked"
    assert "excluded_company" in p["summary"]["blocked_by"]


def test_guard_cooldown_blocked(csv_storage):
    csv_storage.save_vacancies([_vac("100", "GoodCo")])
    csv_storage.save_applications([_app("100", "2026-12-01")])
    # latest=2026-12-01 + 30d = 2027-01-01 > TODAY -> blocked
    p = guard_check.run_checks("100", "GoodCo", TODAY, csv_storage, CFG)
    assert p["status"] == "blocked"
    assert "existing_application" in p["summary"]["blocked_by"]
    assert "cooldown" in p["summary"]["blocked_by"]


def test_guard_reapply_allowed(csv_storage):
    csv_storage.save_vacancies([_vac("100", "GoodCo")])
    csv_storage.save_applications([_app("100", "2026-01-01")])
    # latest=2026-01-01 + 30d = 2026-01-31 < TODAY -> allowed
    p = guard_check.run_checks("100", "GoodCo", TODAY, csv_storage, CFG)
    assert p["status"] == "ok"
    assert p["summary"]["checks"]["existing_application"]["passed"] is True


def test_guard_rnb_respected(csv_storage):
    # повтор_не_ранее в будущем блокирует, даже если кулдаун по дате отклика истёк
    csv_storage.save_vacancies([_vac("100", "GoodCo", rnb="2027-01-01")])
    csv_storage.save_applications([_app("100", "2026-01-01")])
    p = guard_check.run_checks("100", "GoodCo", TODAY, csv_storage, CFG)
    assert p["status"] == "blocked"
    assert "cooldown" in p["summary"]["blocked_by"]
    assert "2027-01-01" in p["summary"]["checks"]["cooldown"]["reason"]


def test_guard_daily_limit(csv_storage):
    cfg = {"applications": {"reapply_cooldown_days": 30, "daily_limit": 3},
           "cycle": {"days": 7}}
    csv_storage.save_vacancies([_vac("100", "GoodCo")])
    csv_storage.save_applications([
        _app("201", "2026-12-24"), _app("202", "2026-12-24"), _app("203", "2026-12-24"),
    ])
    p = guard_check.run_checks("100", "GoodCo", TODAY, csv_storage, cfg)
    assert p["status"] == "blocked"
    assert "daily_limit" in p["summary"]["blocked_by"]
    # у 100 нет своих откликов -> existing_application passed
    assert p["summary"]["checks"]["existing_application"]["passed"] is True


def test_guard_cycle_limit(csv_storage):
    cfg = {"applications": {"reapply_cooldown_days": 30, "cycle_limit": 3},
           "cycle": {"days": 7}}
    csv_storage.save_vacancies([_vac("100", "GoodCo")])
    csv_storage.save_applications([
        _app("201", "2026-12-20"), _app("202", "2026-12-21"), _app("203", "2026-12-22"),
    ])
    # window_start = 2026-12-17; все 3 в окне -> cycle_count=3 >= 3 -> blocked
    p = guard_check.run_checks("100", "GoodCo", TODAY, csv_storage, cfg)
    assert p["status"] == "blocked"
    assert "cycle_limit" in p["summary"]["blocked_by"]


def test_guard_company_unknown(csv_storage):
    # vid не найден в vacancies, company не передан -> "company unknown"
    p = guard_check.run_checks("999", "", TODAY, csv_storage, CFG)
    assert p["status"] == "blocked"
    assert "excluded_company" in p["summary"]["blocked_by"]
    assert "unknown" in p["summary"]["checks"]["excluded_company"]["reason"]


def test_guard_company_resolved_from_vacancy(csv_storage):
    csv_storage.save_vacancies([_vac("100", "GoodCo")])
    p = guard_check.run_checks("100", "", TODAY, csv_storage, CFG)
    # компания не передана -> берётся из vacancies.csv
    assert p["summary"]["company"] == "GoodCo"
    assert p["status"] == "ok"


def test_guard_error_no_args(csv_storage):
    p = guard_check.run_checks("", "", TODAY, csv_storage, CFG)
    assert p["status"] == "error"
    assert p["errors"]


# =================================================================== record_apply

def test_record_ok(csv_storage):
    csv_storage.save_vacancies([{
        "id": "100", "резюме": "R1", "компания": "GoodCo",
        "вакансия": "Go Dev", "статус": "рассматриваю",
    }])
    res = record_apply.record("100", "R1", None, None, "hyp", "cust",
                              "2026-12-24", csv_storage, CFG)
    assert res["status"] == "ok"
    a = res["application"]
    assert a["created"] is True
    assert a["статус"] == "отправлен"
    v = res["vacancy"]
    assert v["old_status"] == "рассматриваю"
    assert v["new_status"] == "отклик"
    assert v["повтор_не_ранее"] == "2027-01-23"
    # компания/название подтянуты из вакансии
    apps = csv_storage.load_applications()
    assert len(apps) == 1
    assert apps[0]["компания"] == "GoodCo"
    assert apps[0]["вакансия"] == "Go Dev"
    assert apps[0]["гипотеза"] == "hyp"
    assert apps[0]["кастомизация"] == "cust"


def test_record_blocked_excluded(csv_ws, csv_storage):
    _profile(csv_ws, PROFILE_EXCL)
    csv_storage.save_vacancies([{
        "id": "100", "резюме": "R1", "компания": "BadCo", "вакансия": "Go Dev",
    }])
    res = record_apply.record("100", "R1", None, None, "", "", "2026-12-24",
                              csv_storage, CFG)
    assert res["status"] == "blocked"
    assert "excluded_company" in res["guard"]["summary"]["blocked_by"]
    # ничего не записано
    assert csv_storage.load_applications() == []


def test_record_error_no_id(csv_storage):
    res = record_apply.record("", "R1", None, None, "", "", "2026-12-24",
                              csv_storage, CFG)
    assert res["status"] == "error"


def test_record_error_bad_resume(csv_storage):
    res = record_apply.record("100", "R3", None, None, "", "", "2026-12-24",
                              csv_storage, CFG)
    assert res["status"] == "error"
    assert any("R1 or R2" in e for e in res["errors"])


def test_record_same_day_no_regress(csv_storage):
    # кулдаун=0, чтобы гвард пропустил повторную фиксацию в тот же день
    cfg = {"applications": {"reapply_cooldown_days": 0}, "cycle": {"days": 7}}
    csv_storage.save_vacancies([{
        "id": "100", "резюме": "R1", "компания": "GoodCo", "вакансия": "Go Dev",
    }])
    csv_storage.save_applications([{
        "вакансия_id": "100", "резюме": "R1", "дата": "2026-12-24",
        "статус": "приглашение",
    }])
    res = record_apply.record("100", "R1", None, None, "", "", "2026-12-24",
                              csv_storage, cfg)
    assert res["status"] == "ok"
    assert res["application"]["created"] is False
    # статус не откатывается с «приглашение» на «отправлен»
    apps = csv_storage.load_applications()
    assert apps[0]["статус"] == "приглашение"


def test_record_vacancy_forward_only(csv_storage):
    # вакансия уже на «собеседование» -> не откатывается на «отклик»
    csv_storage.save_vacancies([{
        "id": "100", "резюме": "R1", "компания": "GoodCo", "вакансия": "Go Dev",
        "статус": "собеседование",
    }])
    res = record_apply.record("100", "R1", None, None, "", "", "2026-12-24",
                              csv_storage, CFG)
    assert res["status"] == "ok"
    assert res["vacancy"]["new_status"] == "собеседование"


# =================================================================== sync_negotiations

def _neg_file(tmp_path, name, items, chats=None):
    p = tmp_path / name
    p.write_text(json.dumps({"items": items, "chats": chats or []}),
                 encoding="utf-8")
    return str(p)


def test_load_negotiations_merge_first_wins(tmp_path):
    f1 = _neg_file(tmp_path, "p1.json",
                   [{"id": "1", "status": "Просмотрен"},
                    {"id": "2", "status": "Отказ"}],
                   chats=[{"chat_id": "c1"}])
    f2 = _neg_file(tmp_path, "p2.json",
                   [{"id": "2", "status": "Приглашение"},
                    {"id": "3", "status": "Отказ"}],
                   chats=[{"chat_id": "c1"}, {"chat_id": "c2"}])
    items, chats = sync_negotiations.load_negotiations([f1, f2])
    # первый файл приоритетнее: id=2 из p1 (Отказ), не из p2 (Приглашение)
    assert set(items) == {"1", "2", "3"}
    assert items["2"]["status"] == "Отказ"
    # чаты дедуплицированы по chat_id
    assert [c["chat_id"] for c in chats] == ["c1", "c2"]


def test_latest_app_index():
    apps = [
        {"вакансия_id": "100", "дата": "2026-12-01"},
        {"вакансия_id": "100", "дата": "2026-12-05"},
        {"вакансия_id": "200", "дата": "2026-12-10"},
    ]
    assert sync_negotiations.latest_app_index(apps, "100") == 1
    assert sync_negotiations.latest_app_index(apps, "200") == 2
    assert sync_negotiations.latest_app_index(apps, "999") is None


def test_sync_app_and_vacancy_forward(tmp_path, csv_storage):
    csv_storage.save_applications([{
        "вакансия_id": "100", "резюме": "R1", "дата": "2026-12-01",
        "статус": "отправлен",
    }])
    csv_storage.save_vacancies([{
        "id": "100", "резюме": "R1", "статус": "не просмотрена",
    }])
    f = _neg_file(tmp_path, "n.json",
                  [{"id": "100", "status": "Просмотрен",
                    "title": "Go Dev", "company": "GoodCo"}])
    res = sync_negotiations.sync([f], csv_storage)
    assert res["status"] == "ok"
    assert res["items_total"] == 1
    assert res["applications_updated"] == [{
        "вакансия_id": "100", "резюме": "R1",
        "old": "отправлен", "new": "просмотрен", "hh_status": "Просмотрен",
    }]
    assert res["vacancies_updated"] == [{
        "id": "100", "резюме": "R1",
        "old": "не просмотрена", "new": "отклик", "hh_status": "Просмотрен",
    }]
    # записано в storage
    apps = {r["вакансия_id"]: r for r in csv_storage.load_applications()}
    assert apps["100"]["статус"] == "просмотрен"
    vacs = {r["id"]: r for r in csv_storage.load_vacancies()}
    assert vacs["100"]["статус"] == "отклик"
    # примечание дописано
    assert "hh: Просмотрен" in apps["100"]["примечания"]


def test_sync_no_regress(tmp_path, csv_storage):
    # app уже «приглашение» -> «Просмотрен» (ниже по рангу) не откатывает
    csv_storage.save_applications([{
        "вакансия_id": "100", "резюме": "R1", "дата": "2026-12-01",
        "статус": "приглашение",
    }])
    f = _neg_file(tmp_path, "n.json", [{"id": "100", "status": "Просмотрен"}])
    res = sync_negotiations.sync([f], csv_storage)
    assert res["applications_updated"] == []
    apps = csv_storage.load_applications()
    assert apps[0]["статус"] == "приглашение"


def test_sync_terminal_unchanged(tmp_path, csv_storage):
    # app «отказ» (терминальный) -> «Приглашение» не меняет
    csv_storage.save_applications([{
        "вакансия_id": "100", "резюме": "R1", "дата": "2026-12-01",
        "статус": "отказ",
    }])
    f = _neg_file(tmp_path, "n.json", [{"id": "100", "status": "Приглашение"}])
    res = sync_negotiations.sync([f], csv_storage)
    assert res["applications_updated"] == []
    apps = csv_storage.load_applications()
    assert apps[0]["статус"] == "отказ"


def test_sync_unmatched(tmp_path, csv_storage):
    # нет строки в applications -> unmatched
    f = _neg_file(tmp_path, "n.json",
                  [{"id": "999", "status": "Просмотрен",
                    "title": "Go Dev", "company": "GoodCo"}])
    res = sync_negotiations.sync([f], csv_storage)
    assert res["applications_updated"] == []
    assert len(res["unmatched"]) == 1
    assert res["unmatched"][0]["id"] == "999"
    assert res["unmatched"][0]["hh_status"] == "Просмотрен"


def test_sync_dry_run_no_write(tmp_path, csv_storage):
    csv_storage.save_applications([{
        "вакансия_id": "100", "резюме": "R1", "дата": "2026-12-01",
        "статус": "отправлен",
    }])
    f = _neg_file(tmp_path, "n.json", [{"id": "100", "status": "Просмотрен"}])
    res = sync_negotiations.sync([f], csv_storage, dry_run=True)
    # результат посчитан, но в storage не записано
    assert len(res["applications_updated"]) == 1
    apps = csv_storage.load_applications()
    assert apps[0]["статус"] == "отправлен"


def test_sync_chats_report(tmp_path, csv_storage):
    csv_storage.save_applications([{
        "вакансия_id": "100", "резюме": "R1", "дата": "2026-12-01",
        "статус": "отправлен", "вакансия": "Go Dev",
    }])
    f = _neg_file(tmp_path, "n.json", [],
                  chats=[{"chat_id": "c1", "title": "Go Dev",
                          "company": "GoodCo", "last_message": "Привет"}])
    res = sync_negotiations.sync([f], csv_storage)
    assert len(res["chats"]) == 1
    c = res["chats"][0]
    assert c["needs_attention"] is True
    assert c["matched_vacancy_id"] == "100"


# =================================================================== triage_vacancies

TRIAGE_CFG = {
    "triage": {
        "max_fetch_queue": 50,
        "keywords": {"R1": {"strong": ["go", "python"], "medium": ["backend"]}},
    },
}
TRIAGE_STATE = {"version": 1, "updated": "", "processed": {"R1": ["999"], "R2": []}}
TRIAGE_EXCLUDED = [{"name": "BadCo", "employer_id": "", "reason": "тест", "since": ""}]


def test_score_item():
    kw = {"strong": ["go", "python"], "medium": ["backend"]}
    score, matched = triage_vacancies.score_item(
        {"title": "Go Backend", "company": "ACME", "remote": True}, kw)
    assert score == 4  # go(strong 2) + backend(medium 1) + remote(1)
    assert set(matched) == {"go", "backend"}
    # word-boundary: "golang" не матчит "go"
    score2, matched2 = triage_vacancies.score_item(
        {"title": "Golang Dev", "company": "ACME"}, kw)
    assert score2 == 0
    assert matched2 == []
    # case-insensitive
    score3, _ = triage_vacancies.score_item({"title": "GO dev", "company": ""}, kw)
    assert score3 == 2


def test_compact_for_llm():
    vac = {"id": "1", "title": "Go Dev", "company": "ACME", "exp": "3 года",
           "remote": True, "salary": "100k", "schedule": "гибкий",
           "key_skills": ["go"], "description": "Нужен Go-разработчик"}
    res = triage_vacancies.compact_for_llm(vac, {"common": [], "key": ["Go"], "niche": []})
    assert res["id"] == "1"
    assert res["pre_matched"] == {"common": [], "key": ["Go"], "niche": []}
    assert "Go Dev" in res["text_snippet"]
    assert "(удалённо)" in res["text_snippet"]
    assert "Нужен Go-разработчик" in res["text_snippet"]


def test_compact_for_llm_snippet_limit():
    vac = {"id": "1", "title": "T", "description": "x" * 5000}
    res = triage_vacancies.compact_for_llm(vac, {})
    assert len(res["text_snippet"]) <= 1400


def test_triage_resume_exclusions_and_scoring():
    items = [
        {"id": "1", "title": "Go Developer", "company": "ACME", "remote": True},
        {"id": "2", "title": "Python Backend Dev", "company": "Beta"},
        {"id": "3", "title": "Accountant", "company": "Gamma"},
        {"id": "999", "title": "Go Dev", "company": "Delta"},
        {"id": "5", "title": "Go Dev", "company": "BadCo"},
        {"id": "", "title": "No ID", "company": "X"},
        {"id": "1", "title": "Dup", "company": "Y"},
    ]
    res = triage_vacancies.triage_resume(items, "R1", TRIAGE_CFG, TRIAGE_STATE, TRIAGE_EXCLUDED)
    # excluded: 999 (processed) + 5 (excluded_company)
    assert len(res["excluded"]) == 2
    reasons = {e["id"]: e["reason"] for e in res["excluded"]}
    assert reasons["999"] == "processed"
    assert reasons["5"] == "excluded_company"
    # candidates: 1, 2, 3 (dedup + skip empty id)
    assert [c["id"] for c in res["candidates"]] == ["1", "2", "3"]
    scores = {c["id"]: c["score"] for c in res["candidates"]}
    assert scores["1"] == 3  # go(strong) + remote
    assert scores["2"] == 3  # python(strong) + backend(medium)
    assert scores["3"] == 0
    # fetch_queue: по убыванию score, стабильно
    assert res["fetch_queue"] == ["1", "2", "3"]


def test_triage_resume_max_fetch_queue():
    items = [{"id": str(i), "title": "Go Dev", "company": f"C{i}"} for i in range(5)]
    cfg = {"triage": {"max_fetch_queue": 2, "keywords": {"R1": {"strong": ["go"]}}}}
    res = triage_vacancies.triage_resume(items, "R1", cfg, TRIAGE_STATE, [])
    assert len(res["candidates"]) == 5
    assert len(res["fetch_queue"]) == 2
    assert res["fetch_queue"] == ["0", "1"]  # все равные score -> исходный порядок


def test_merge_search(tmp_path):
    (tmp_path / "r1_p1.json").write_text(json.dumps({
        "items": [{"id": "1", "title": "A"}, {"id": "2", "title": "B"}]}), encoding="utf-8")
    (tmp_path / "r1_p2.json").write_text(json.dumps({
        "items": [{"id": "2", "title": "B-dup"}, {"id": "3", "title": "C"}]}), encoding="utf-8")
    (tmp_path / "r2_p1.json").write_text(json.dumps({
        "items": [{"id": "9", "title": "R2"}]}), encoding="utf-8")
    (tmp_path / "r1_p3.json").write_text("{bad json", encoding="utf-8")
    items = triage_vacancies.merge_search(str(tmp_path), "R1")
    # порядок страниц p1->p2; дедуп id=2 (первый); битый p3 пропущен; r2 не наш
    assert [it["id"] for it in items] == ["1", "2", "3"]
    assert items[1]["title"] == "B"  # первая встреча побеждает


def test_pre_matched_for():
    compiled, exp = triage_vacancies.load_skill_index()
    assert compiled  # реальная таксономия грузится
    res = triage_vacancies.pre_matched_for(
        {"title": "Go Backend", "company": "ACME", "exp": "3 года"}, compiled, exp)
    assert "Go" in res["key"]
    # пустой index -> пустые слои
    empty = triage_vacancies.pre_matched_for({"title": "Go"}, [], [])
    assert empty == {"common": [], "key": [], "niche": []}


def test_triage_main_end_to_end(tmp_path, capsys):
    search_dir = tmp_path / "search"
    search_dir.mkdir()
    (search_dir / "r1_p1.json").write_text(json.dumps({
        "page": 1, "resume": "R1", "total": 3,
        "items": [
            {"id": "1", "title": "Go Developer", "company": "ACME", "remote": True},
            {"id": "2", "title": "Python Developer", "company": "Beta"},
            {"id": "3", "title": "Accountant", "company": "Gamma"},
        ],
    }), encoding="utf-8")
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    rc = triage_vacancies.main([
        "--resume", "R1", "--search-dir", str(search_dir),
        "--data-dir", str(data_dir), "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "ok"
    s = out["summary"]["R1"]
    assert s["total"] == 3
    assert s["excluded"] == 0
    assert s["candidates"] == 3
    assert s["fetch_queue"] == 3
    assert s["for_llm"] == 3
    assert s["chunks"] == 1
    # файлы записаны
    assert (search_dir / "triage_r1.json").exists()
    assert (search_dir / "for_llm_r1.json").exists()
    assert (search_dir / "chunk_r1_01.json").exists()
    triage_data = json.loads((search_dir / "triage_r1.json").read_text(encoding="utf-8"))
    assert triage_data["resume"] == "R1"
    assert triage_data["total"] == 3


def test_triage_main_no_search(tmp_path, capsys):
    search_dir = tmp_path / "empty"
    search_dir.mkdir()
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    rc = triage_vacancies.main([
        "--resume", "R1", "--search-dir", str(search_dir),
        "--data-dir", str(data_dir), "--json"])
    assert rc == 1
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "error"
    assert out["summary"]["R1"]["total"] == 0
    assert any("нет поисковых JSON" in e for e in out["errors"])


# =================================================================== apply_triage

def test_derive_format():
    assert apply_triage.derive_format({"remote": True}) == "удалённо"
    assert apply_triage.derive_format({"cond": "гибрид"}) == "гибрид"
    assert apply_triage.derive_format({"cond": "удалённо, гибрид"}) == "гибрид/удалённо"
    assert apply_triage.derive_format({}) == "офис"
    assert apply_triage.derive_format({"remote": True, "loc": "Москва, Россия"}) == \
        "удалённо (Москва)"


def test_derive_salary():
    assert apply_triage.derive_salary({}) == "не указана"
    assert apply_triage.derive_salary({"salary": "не указана"}) == "не указана"
    assert apply_triage.derive_salary({"salary": "100k-150k"}) == "100k-150k"


def test_parse_fit_score():
    assert apply_triage.parse_fit_score(8) == 8
    assert apply_triage.parse_fit_score("7") == 7
    assert apply_triage.parse_fit_score(0) is None
    assert apply_triage.parse_fit_score(11) is None
    assert apply_triage.parse_fit_score("abc") is None
    assert apply_triage.parse_fit_score(None) is None


def test_load_details(tmp_path):
    (tmp_path / "details_r1_20260101_120000_1.json").write_text(json.dumps([
        {"id": "1", "company": "A", "title": "T1"}]), encoding="utf-8")
    (tmp_path / "details_r1_20260102_120000_2.json").write_text(json.dumps([
        {"id": "1", "company": "B", "title": "T1-new"},
        {"id": "2", "company": "C", "title": "T2"}]), encoding="utf-8")
    (tmp_path / "details_r2_20260101_120000_1.json").write_text(json.dumps([
        {"id": "9", "company": "R2"}]), encoding="utf-8")
    by_id = apply_triage.load_details(str(tmp_path), "R1")
    assert set(by_id) == {"1", "2"}  # r2 не наш
    assert by_id["1"]["company"] == "B"  # новый файл перекрывает старый
    assert by_id["2"]["title"] == "T2"


def test_pool_phase_new_rows(csv_storage):
    triage = {
        "excluded": [
            {"id": "100", "title": "Go Dev", "company": "BadCo",
             "reason": "excluded_company", "excluded_company": "BadCo"},
        ],
        "candidates": [
            {"id": "200", "title": "Python Dev", "company": "GoodCo"},
            {"id": "300", "title": "Accountant", "company": "XCo"},
        ],
    }
    created, updated, excluded_marked = apply_triage.pool_phase(triage, "R1", csv_storage)
    assert (created, updated, excluded_marked) == (3, 0, 1)
    by_id = {r["id"]: r for r in csv_storage.load_vacancies("R1")}
    assert by_id["100"]["статус"] == "отсеяна_авто"
    assert "BadCo" in by_id["100"]["примечания"]
    assert by_id["200"]["статус"] == "не просмотрена"
    assert by_id["300"]["статус"] == "не просмотрена"
    assert by_id["200"]["url"] == "https://hh.ru/vacancy/200"
    state = csv_storage.load_state()
    assert "100" in state["processed"]["R1"]


def test_pool_phase_existing_patch(csv_storage):
    csv_storage.upsert_vacancy({
        "id": "200", "резюме": "R1", "компания": "GoodCo", "статус": "не просмотрена",
    })
    triage = {"excluded": [], "candidates": [
        {"id": "200", "title": "Python Dev", "company": "OtherCo"}]}
    created, updated, excluded_marked = apply_triage.pool_phase(triage, "R1", csv_storage)
    # компания уже заполнена -> не затирается; вакансия была пустая -> заполнена
    assert (created, updated, excluded_marked) == (0, 1, 0)
    row = csv_storage.find_vacancy("200", "R1")
    assert row["компания"] == "GoodCo"
    assert row["вакансия"] == "Python Dev"
    assert row["статус"] == "не просмотрена"


def test_pool_phase_excluded_no_downgrade(csv_storage):
    csv_storage.upsert_vacancy({
        "id": "100", "резюме": "R1", "компания": "BadCo", "статус": "отклик",
    })
    triage = {"excluded": [
        {"id": "100", "title": "Go Dev", "company": "BadCo",
         "reason": "excluded_company", "excluded_company": "BadCo"}],
        "candidates": []}
    created, updated, excluded_marked = apply_triage.pool_phase(triage, "R1", csv_storage)
    row = csv_storage.find_vacancy("100", "R1")
    assert row["статус"] == "отклик"  # не деградирует
    assert excluded_marked == 0  # advanced-статус не помечается
    state = csv_storage.load_state()
    assert "100" not in state["processed"]["R1"]


def test_research_phase(csv_storage):
    csv_storage.upsert_vacancy({
        "id": "200", "резюме": "R1", "статус": "не просмотрена"})
    classified = [{"id": "200", "req_common": "Python; Docker", "req_key": "Go",
                   "req_niche": "", "relevance": "высокая", "important": "Go",
                   "fit_score": 8}]
    details = {"200": {"company": "GoodCo", "title": "Python Dev", "salary": "100k",
                       "cond": "удалённо", "loc": "Москва", "remote": True}}
    triage_by_id = {"200": {"id": "200", "title": "Python Dev", "company": "GoodCo"}}
    n = apply_triage.research_phase(classified, details, triage_by_id, "R1", csv_storage)
    assert n == 1
    row = csv_storage.find_vacancy("200", "R1")
    assert row["статус"] == "рассматриваю"  # высокая релевантность
    assert row["вилка"] == "100k"
    assert row["формат"] == "удалённо (Москва)"
    assert row["fit_score"] == "8"
    assert row["релевантность"] == "высокая"
    assert row["треб_ключевые"] == "Go"
    research = csv_storage.load_research()
    assert len(research) == 1
    assert research[0]["id"] == "200"
    assert research[0]["вилка"] == "100k"
    state = csv_storage.load_state()
    assert "200" in state["processed"]["R1"]


def test_research_phase_status_no_rollback(csv_storage):
    csv_storage.upsert_vacancy({
        "id": "200", "резюме": "R1", "статус": "отклик",
        "вилка": "90k", "формат": "офис (СПб)"})
    classified = [{"id": "200", "relevance": "высокая", "fit_score": 9}]
    n = apply_triage.research_phase(classified, {}, {}, "R1", csv_storage)
    assert n == 1
    row = csv_storage.find_vacancy("200", "R1")
    assert row["статус"] == "отклик"  # не откатывается (в конвейере)
    assert row["вилка"] == "90k"  # новая «не указана» -> старая сохраняется
    assert row["формат"] == "офис (СПб)"  # новый пустой -> старый сохраняется
    assert row["fit_score"] == "9"


def _make_data_dir(tmp_path):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "vacancies.csv").write_text(
        "id,резюме,найдено,исследовано,компания,вакансия,url,вилка,формат,"
        "релевантность,fit_score,важное,треб_общие,треб_ключевые,треб_нишевые,"
        "статус,топ10,отклик,повтор_не_ранее,примечания\n",
        encoding="utf-8",
    )
    (data_dir / "applications.csv").write_text(
        "вакансия_id,резюме,дата,компания,вакансия,гипотеза,кастомизация,статус,примечания\n",
        encoding="utf-8",
    )
    (data_dir / "vacancies_research.csv").write_text(
        "дата,id,резюме,компания,вакансия,треб_общие,треб_ключевые,треб_нишевые,"
        "вилка,формат,релевантность,топ10\n",
        encoding="utf-8",
    )
    return data_dir


def test_apply_main_pool_only(tmp_path, capsys):
    data_dir = _make_data_dir(tmp_path)
    search_dir = tmp_path / "search"
    search_dir.mkdir()
    (search_dir / "triage_r1.json").write_text(json.dumps({
        "excluded": [
            {"id": "100", "title": "Go Dev", "company": "BadCo",
             "reason": "excluded_company", "excluded_company": "BadCo"},
        ],
        "candidates": [
            {"id": "200", "title": "Python Dev", "company": "GoodCo"},
        ],
    }), encoding="utf-8")
    rc = apply_triage.main([
        "--resume", "R1", "--search-dir", str(search_dir),
        "--data-dir", str(data_dir), "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "ok"
    s = out["summary"]
    assert s["pool_created"] == 2
    assert s["excluded_marked"] == 1
    assert s["research"] == 0


def test_apply_main_research(tmp_path, capsys):
    data_dir = _make_data_dir(tmp_path)
    search_dir = tmp_path / "search"
    search_dir.mkdir()
    (search_dir / "triage_r1.json").write_text(json.dumps({
        "excluded": [],
        "candidates": [{"id": "200", "title": "Python Dev", "company": "GoodCo"}],
    }), encoding="utf-8")
    (search_dir / "details_r1_20260101_120000_1.json").write_text(json.dumps([
        {"id": "200", "company": "GoodCo", "title": "Python Dev", "salary": "100k",
         "cond": "удалённо", "loc": "Москва", "remote": True},
    ]), encoding="utf-8")
    cls_path = tmp_path / "classified.json"
    cls_path.write_text(json.dumps([
        {"id": "200", "req_common": "Python; Docker", "req_key": "Go",
         "req_niche": "", "relevance": "высокая", "important": "Go", "fit_score": 8},
    ]), encoding="utf-8")
    rc = apply_triage.main([
        "--resume", "R1", "--search-dir", str(search_dir),
        "--data-dir", str(data_dir), "--classified", str(cls_path), "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "ok"
    s = out["summary"]
    assert s["pool_created"] == 1
    assert s["research"] == 1


def test_apply_main_missing_triage(tmp_path, capsys):
    data_dir = _make_data_dir(tmp_path)
    search_dir = tmp_path / "search"
    search_dir.mkdir()
    rc = apply_triage.main([
        "--resume", "R1", "--search-dir", str(search_dir),
        "--data-dir", str(data_dir), "--json"])
    assert rc == 1
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "error"
    assert any("нет triage-файла" in e for e in out["errors"])


# =================================================================== stats

def test_week_label():
    assert stats.week_label(0) == "эта неделя"
    assert stats.week_label(1) == "прошлая"
    assert stats.week_label(2) == "до этой"
    assert stats.week_label(3) == "3 недель назад"


def test_iso_week_start():
    # 2026-12-24 — четверг; понедельник той же недели = 2026-12-21
    assert stats.iso_week_start(date(2026, 12, 24)) == date(2026, 12, 21)
    # понедельник мапится в себя
    assert stats.iso_week_start(date(2026, 12, 21)) == date(2026, 12, 21)
    # воскресенье мапится на понедельник
    assert stats.iso_week_start(date(2026, 12, 27)) == date(2026, 12, 21)


def test_load_window_weeks():
    assert stats.load_window_weeks({}) == 3
    assert stats.load_window_weeks({"stats": {"window_weeks": 5}}) == 5
    assert stats.load_window_weeks({"stats": {"window_weeks": 0}}) == 1
    assert stats.load_window_weeks({"stats": {"window_weeks": "abc"}}) == 3
    assert stats.load_window_weeks({"stats": {"window_weeks": None}}) == 3


def test_bar():
    assert stats.bar(0) == ""
    assert stats.bar(-5) == ""
    assert stats.bar(3) == "███"
    assert stats.bar(40) == "█" * 40
    assert stats.bar(45) == "█" * 40 + "…(+5)"


def test_compute_metrics():
    ref = date(2026, 12, 24)
    ws = stats.iso_week_start(ref)
    this_monday = ws
    last_monday = ws - dt.timedelta(weeks=1)
    two_ago_monday = ws - dt.timedelta(weeks=2)
    outside = ws - dt.timedelta(weeks=5)
    apps = [
        {"дата": this_monday.isoformat(), "статус": "приглашение"},
        {"дата": this_monday.isoformat(), "статус": "отказ"},
        {"дата": this_monday.isoformat(), "статус": "отправлен"},
        {"дата": last_monday.isoformat(), "статус": "собеседование"},
        {"дата": two_ago_monday.isoformat(), "статус": "оффер"},
        {"дата": outside.isoformat(), "статус": "отказ"},  # вне окна
    ]
    vacs = [
        {"найдено": this_monday.isoformat(), "статус": "рассматриваю"},
        {"найдено": this_monday.isoformat(), "статус": "не просмотрена"},
        {"найдено": last_monday.isoformat(), "статус": "проанализирована"},
    ]
    result = stats.compute(apps, vacs, ref, 3)
    w = result["weeks"]
    assert w[0]["отклики"] == 3
    assert w[0]["приглашения"] == 1
    assert w[0]["отказы"] == 1
    assert w[0]["безответа"] == 1
    assert w[0]["исследовано"] == 1
    assert w[1]["отклики"] == 1
    assert w[1]["приглашения"] == 1  # собеседование
    assert w[1]["исследовано"] == 1
    assert w[2]["отклики"] == 1
    assert w[2]["приглашения"] == 1  # оффер
    # вне окна не учитывается: всего 5 откликов в окне
    assert sum(w[i]["отклики"] for i in range(3)) == 5
    assert result["week_start"] == ws
    # по дням — только текущая неделя (7 дней)
    assert len(result["days"]) == 7
    assert result["days"][this_monday]["отклики"] == 3


def test_to_json_summary():
    ref = date(2026, 12, 24)
    ws = stats.iso_week_start(ref)
    apps = [{"дата": ws.isoformat(), "статус": "приглашение"}]
    result = stats.compute(apps, [], ref, 3)
    s = stats.to_json_summary(result, ref)
    assert s["window_weeks"] == 3
    assert s["ref"] == "2026-12-24"
    assert s["week_start"] == ws.isoformat()
    assert s["total_apps"] == 1
    assert s["weeks"]["0"]["отклики"] == 1
    assert s["weeks"]["0"]["приглашения"] == 1
    assert len(s["days"]) == 7


def test_render():
    ref = date(2026, 12, 24)
    ws = stats.iso_week_start(ref)
    apps = [{"дата": ws.isoformat(), "статус": "приглашение"}]
    result = stats.compute(apps, [], ref, 3)
    md = stats.render(result, ref)
    assert "# Статистика поиска работы" in md
    assert "Срез на: **2026-12-24**" in md
    assert "Сводка по неделям" in md
    assert "По дням" in md


def test_stats_main_end_to_end(tmp_path, capsys):
    data_dir = _make_data_dir(tmp_path)
    with open(data_dir / "applications.csv", "a", encoding="utf-8") as f:
        f.write("100,R1,2026-12-24,GoodCo,Go Dev,h,c,приглашение,\n")
    rc = stats.main(["--data-dir", str(data_dir), "--date", "2026-12-24", "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "ok"
    assert out["summary"]["window_weeks"] == 3
    assert out["summary"]["total_apps"] == 1
    assert out["summary"]["weeks"]["0"]["приглашения"] == 1
    assert (data_dir / "stats.md").exists()


def test_stats_main_bad_date(tmp_path, capsys):
    data_dir = _make_data_dir(tmp_path)
    rc = stats.main(["--data-dir", str(data_dir), "--date", "not-a-date", "--json"])
    assert rc == 1
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "error"


# =================================================================== analyze_requirements

def test_tokens():
    assert analyze_requirements.tokens("Python; Docker; ; —") == ["python", "docker"]
    assert analyze_requirements.tokens("") == []
    assert analyze_requirements.tokens("  Go ") == ["go"]


def test_analyze():
    rows = [
        {"id": "1", "дата": "2026-11-05", "треб_общие": "Python; Docker",
         "треб_ключевые": "Go", "треб_нишевые": ""},
        {"id": "2", "дата": "2026-12-03", "треб_общие": "Python",
         "треб_ключевые": "Go; Kafka", "треб_нишевые": "MCP"},
    ]
    s = analyze_requirements.analyze(rows)
    assert s["events"] == 2
    assert s["unique_vacancies"] == 2
    assert s["period"]["from"] == "2026-11-05"
    assert s["period"]["to"] == "2026-12-03"
    assert s["period"]["months"] == ["2026-11", "2026-12"]
    assert dict(s["tiers"]["общие"])["python"] == 2
    assert dict(s["tiers"]["общие"])["docker"] == 1
    assert dict(s["tiers"]["ключевые"])["go"] == 2
    assert dict(s["tiers"]["ключевые"])["kafka"] == 1
    assert dict(s["tiers"]["нишевые"])["mcp"] == 1
    m = s["monthly"]["ключевые"]
    assert m[0]["month"] == "2026-11"
    assert set(m[0]["new"]) == {"go"}
    assert m[1]["month"] == "2026-12"
    assert set(m[1]["new"]) == {"kafka"}


def test_analyze_empty():
    s = analyze_requirements.analyze([])
    assert s["events"] == 0
    assert s["period"] == {}


def test_render_markdown():
    rows = [{"id": "1", "дата": "2026-11-05", "треб_общие": "Python",
             "треб_ключевые": "Go", "треб_нишевые": ""}]
    md = analyze_requirements.render_markdown(analyze_requirements.analyze(rows))
    assert "# Динамика требований к вакансиям" in md
    assert "событий исследований: 1" in md
    assert "## общие" in md
    assert "Динамика по месяцам" in md
    # пустой лог
    md_empty = analyze_requirements.render_markdown(analyze_requirements.analyze([]))
    assert "(лог пуст)" in md_empty


def test_analyze_main_end_to_end(tmp_path, capsys):
    data_dir = _make_data_dir(tmp_path)
    with open(data_dir / "vacancies_research.csv", "a", encoding="utf-8") as f:
        f.write("2026-11-05,100,R1,GoodCo,Go Dev,Python; Docker,Go,,100k,удалённо,высокая,да\n")
    rc = analyze_requirements.main(["--data-dir", str(data_dir), "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "ok"
    assert out["summary"]["events"] == 1
    assert out["summary"]["unique_vacancies"] == 1


def test_analyze_main_log_file(tmp_path, capsys):
    log = tmp_path / "research.csv"
    log.write_text(
        "дата,id,резюме,компания,вакансия,треб_общие,треб_ключевые,треб_нишевые,"
        "вилка,формат,релевантность,топ10\n"
        "2026-11-05,100,R1,GoodCo,Go Dev,Python,Go,,100k,удалённо,высокая,да\n",
        encoding="utf-8")
    rc = analyze_requirements.main(["--log", str(log), "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "ok"
    assert out["summary"]["events"] == 1


def test_analyze_main_empty(tmp_path, capsys):
    data_dir = _make_data_dir(tmp_path)  # пустой research csv
    rc = analyze_requirements.main(["--data-dir", str(data_dir)])
    assert rc == 0
    assert "лог пуст" in capsys.readouterr().out


# =================================================================== score_resume

def test_load_golden_list(tmp_path):
    p = tmp_path / "g.json"
    p.write_text(json.dumps([{"id": "1"}]), encoding="utf-8")
    vacs, err = score_resume.load_golden(str(p))
    assert err is None
    assert vacs == [{"id": "1"}]


def test_load_golden_dict(tmp_path):
    p = tmp_path / "g.json"
    p.write_text(json.dumps({"vacancies": [{"id": "1"}]}), encoding="utf-8")
    vacs, err = score_resume.load_golden(str(p))
    assert err is None
    assert vacs == [{"id": "1"}]


def test_load_golden_missing(tmp_path):
    vacs, err = score_resume.load_golden(str(tmp_path / "nope.json"))
    assert vacs == []
    assert "not found" in err


def test_load_golden_not_a_list(tmp_path):
    p = tmp_path / "g.json"
    p.write_text(json.dumps({"vacancies": "oops"}), encoding="utf-8")
    vacs, err = score_resume.load_golden(str(p))
    assert vacs == []
    assert "not a list" in err


def test_load_golden_unexpected_format(tmp_path):
    p = tmp_path / "g.json"
    p.write_text(json.dumps(42), encoding="utf-8")
    vacs, err = score_resume.load_golden(str(p))
    assert vacs == []
    assert "unexpected golden format" in err


def test_split_years():
    assert score_resume.split_years("5 лет опыта") == (5, "  опыта")
    assert score_resume.split_years("3 года") == (3, " ")
    assert score_resume.split_years("no years here") == (None, "no years here")
    assert score_resume.split_years("10+ лет") == (10, " ")


def test_tokens_of():
    assert score_resume.tokens_of("Python experience") == ["python", "experience"]
    assert score_resume.tokens_of("опыт работы") == ["опыт", "работы"]
    assert score_resume.tokens_of("Go и Python") == ["go", "python"]


def test_resume_years():
    assert score_resume.resume_years("опыт 5 лет") == 5
    assert score_resume.resume_years("3 года и 7 лет опыта") == 7
    assert score_resume.resume_years("no years") is None


def test_make_checker():
    resume = "Backend developer. 5 лет опыта. Python, Go, Docker, Kafka."
    check = score_resume.make_checker(resume)
    assert check("Python") is True
    assert check("Go") is True
    assert check("Docker") is True
    assert check("Kafka") is True
    assert check("Ruby") is False
    assert check("10 лет опыта") is False  # 5 < 10
    assert check("3 года") is True          # 5 >= 3


def test_score_vacancy():
    vac = {"треб_общие": "Python; Docker", "треб_ключевые": "Go", "треб_нишевые": "MCP"}
    resume = "Python and Go developer. Docker expert."
    check = score_resume.make_checker(resume)
    res = score_resume.score_vacancy(vac, check)
    assert res["layers"]["треб_общие"]["coverage"] == 1.0
    assert res["layers"]["треб_ключевые"]["coverage"] == 1.0
    assert res["layers"]["треб_нишевые"]["coverage"] == 0.0
    assert res["score"] == 0.75


def test_aggregate():
    per = [
        {"score": 0.5, "layers": {
            "треб_общие": {"covered": 1, "total": 2, "coverage": 0.5},
            "треб_ключевые": {"covered": 1, "total": 1, "coverage": 1.0},
            "треб_нишевые": {"covered": 0, "total": 1, "coverage": 0.0}}},
        {"score": 1.0, "layers": {
            "треб_общие": {"covered": 2, "total": 2, "coverage": 1.0},
            "треб_ключевые": {"covered": 1, "total": 1, "coverage": 1.0},
            "треб_нишевые": {"covered": 1, "total": 1, "coverage": 1.0}}},
    ]
    agg = score_resume.aggregate(per)
    assert agg["overall_score"] == 0.75
    assert agg["layers"]["треб_общие"]["coverage"] == 0.75
    assert agg["layers"]["треб_общие"]["covered"] == 3
    assert agg["layers"]["треб_общие"]["total"] == 4
    assert agg["layers"]["треб_нишевые"]["coverage"] == 0.5
    empty = score_resume.aggregate([])
    assert empty["overall_score"] == 0.0
    assert empty["layers"]["треб_ключевые"]["coverage"] == 0.0


def test_score_main_end_to_end(tmp_path, capsys):
    golden = tmp_path / "golden.json"
    golden.write_text(json.dumps([
        {"id": "1", "title": "Go Dev", "company": "A",
         "треб_общие": "Python; Docker", "треб_ключевые": "Go", "треб_нишевые": "Docker"},
    ]), encoding="utf-8")
    resume = tmp_path / "resume.txt"
    resume.write_text("Python and Go developer. Docker expert. 5 лет опыта.", encoding="utf-8")
    rc = score_resume.main(["--resume-text", str(resume), "--golden", str(golden), "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "ok"
    s = out["summary"]
    assert s["golden_vacancies"] == 1
    assert s["overall_score"] == 1.0
    assert s["per_vacancy"][0]["id"] == "1"


def test_score_main_delta(tmp_path, capsys):
    golden = tmp_path / "golden.json"
    golden.write_text(json.dumps([
        {"id": "1", "title": "Go Dev", "company": "A",
         "треб_общие": "Python; Docker", "треб_ключевые": "Go", "треб_нишевые": "Docker"},
    ]), encoding="utf-8")
    resume = tmp_path / "resume.txt"
    resume.write_text("Python and Go developer. Docker expert. 5 лет опыта.", encoding="utf-8")
    before = tmp_path / "before.txt"
    before.write_text("Only Python.", encoding="utf-8")
    rc = score_resume.main(["--resume-text", str(resume), "--before", str(before),
                            "--golden", str(golden), "--json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    s = out["summary"]
    assert s["overall_score"] == 1.0
    assert "before" in s
    assert s["before"]["overall_score"] < 1.0
    assert "delta" in s
    assert s["delta"]["overall"] > 0


def test_score_main_missing_golden(tmp_path, capsys):
    resume = tmp_path / "resume.txt"
    resume.write_text("Python", encoding="utf-8")
    rc = score_resume.main(["--resume-text", str(resume),
                            "--golden", str(tmp_path / "nope.json"), "--json"])
    assert rc == 1
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "error"
    assert any("not found" in e for e in out["errors"])
