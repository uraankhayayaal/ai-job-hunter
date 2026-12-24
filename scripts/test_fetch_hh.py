#!/usr/bin/env python3
"""Детерминированные тесты core/fetch_hh.py / core/known_check.py (без сети).

Запуск: python3 scripts/test_fetch_hh.py [--json]
Коды выхода: 0 = все тесты прошли; 1 = есть провалы.
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import fetch_hh, known_check  # noqa: E402
from core.workspace import Workspace  # noqa: E402

FAILURES = []

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))


def check(name, cond, detail=""):
    if cond:
        print("ok %s" % name)
    else:
        FAILURES.append(name)
        print("FAIL %s %s" % (name, detail))


PROFILE_FIXTURE = """# Профиль

## Исключённые компании

| Компания | employer_id | Причина | С |
|---|---|---|---|
| Компания В | 12345 | не подходит | 2026-01-01 |
"""


def make_search_files(d):
    """r1_p1 (101,102,103), r1_p2 (102 дубль, 104), r2_p1 (201)."""
    def w(name, items):
        with open(os.path.join(d, name), "w", encoding="utf-8") as f:
            json.dump({"page": 1, "resume": "R1", "items": items}, f, ensure_ascii=False)
    w("r1_p1.json", [
        {"id": "101", "company": "Компания А"},
        {"id": "102", "company": "Компания Б"},
        {"id": "103", "company": "Компания В"},
    ])
    w("r1_p2.json", [
        {"id": "102", "company": "Компания Б"},
        {"id": "104", "company": "Компания Г"},
    ])
    w("r2_p1.json", [{"id": "201", "company": "Компания Д"}])


def make_data_dir(d):
    with open(os.path.join(d, "PROFILE.md"), "w", encoding="utf-8") as f:
        f.write(PROFILE_FIXTURE)
    state = {"version": 1, "updated": "2026-12-23",
             "processed": {"R1": ["101"], "R2": []}}
    with open(os.path.join(d, "state.json"), "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False)


def test_merge(tmp):
    make_search_files(tmp)
    items = fetch_hh.merge_search(tmp, "R1")
    ids = [it["id"] for it in items]
    check("merge_order", ids == ["101", "102", "103", "104"], str(ids))
    items2 = fetch_hh.merge_search(tmp, "R2")
    check("merge_resume_filter", [it["id"] for it in items2] == ["201"],
          str([it["id"] for it in items2]))


def test_load_queue(tmp):
    p1 = os.path.join(tmp, "list.json")
    with open(p1, "w", encoding="utf-8") as f:
        json.dump(["1", "2", "3"], f)
    q, r = fetch_hh.load_queue(p1)
    check("load_queue_list", q == ["1", "2", "3"] and r == "", str((q, r)))
    p2 = os.path.join(tmp, "triage.json")
    with open(p2, "w", encoding="utf-8") as f:
        json.dump({"resume": "R2", "fetch_queue": ["9", "8"]}, f)
    q, r = fetch_hh.load_queue(p2)
    check("load_queue_triage", q == ["9", "8"] and r == "R2", str((q, r)))


def test_dedupe():
    out = fetch_hh.dedupe_ids(["a", "b", "a", "c", "", " b "])
    check("dedupe", out == ["a", "b", "c"], str(out))


def test_build_candidates(tmp):
    make_search_files(tmp)
    make_data_dir(tmp)
    ws = Workspace(user_id=1, data_dir=tmp)
    # known: 101 (Компания А, не исключена); исключена компания: 103, 105
    items = fetch_hh.merge_search(tmp, "R1") + [{"id": "105", "company": "Компания В"}]
    cands, excluded = fetch_hh.build_candidates(items, "R1", False, ws.storage)
    check("build_candidates", cands == ["102", "104"] and excluded == 2,
          str((cands, excluded)))
    cands2, excluded2 = fetch_hh.build_candidates(items, "R1", True, ws.storage)
    check("build_candidates_include_known",
          cands2 == ["101", "102", "104"] and excluded2 == 2,
          str((cands2, excluded2)))


def test_process_html():
    cap_html = "<html><body>Подтвердите, что вы не робот</body></html>"
    d, err, cap = fetch_hh.process_html(cap_html, "1")
    check("process_html_captcha", d is None and cap is True, str((d, err, cap)))

    empty_html = "<html><body>hi</body></html>"
    d, err, cap = fetch_hh.process_html(empty_html, "2")
    check("process_html_empty", d is None and not cap and "пустая страница" in err,
          str((d, err, cap)))

    ok_html = "<html><body>" + "".join(
        "<p>Строка вакансии номер %d с деталями и требованиями</p>" % i
        for i in range(1, 30)) + "</body></html>"
    d, err, cap = fetch_hh.process_html(ok_html, "3")
    check("process_html_ok",
          d is not None and d["id"] == "3" and not cap and not d.get("captcha"),
          str((err, d.get("id") if d else None)))


def test_count_details(tmp):
    f1 = os.path.join(tmp, "a.json")
    with open(f1, "w", encoding="utf-8") as f:
        json.dump([{"id": "1"}, {"id": "2"}, {"id": "3"}], f)
    f2 = os.path.join(tmp, "b.json")
    with open(f2, "w", encoding="utf-8") as f:
        json.dump([{"id": "4"}, {"id": "5"}], f)
    fb = os.path.join(tmp, "broken.json")
    with open(fb, "w", encoding="utf-8") as f:
        f.write("{not json")
    check("count_details", fetch_hh.count_details([f1, f2, fb]) == 5,
          str(fetch_hh.count_details([f1, f2, fb])))


def test_known_check(tmp):
    make_data_dir(tmp)
    ws = Workspace(user_id=1, data_dir=tmp)
    state = ws.storage.load_state()
    state["processed"]["R1"] = [str(i) for i in range(1, 21)]
    ws.storage.save_state(state)

    res = known_check.check("R1", [str(i) for i in range(1, 21)], ws.storage, 15)
    check("known_check_stop", res["stop"] is True and res["known"] == 20
          and res["unknown"] == 0, str(res))

    res2 = known_check.check("R1", [str(i) for i in range(1, 11)] + ["999"], ws.storage, 15)
    check("known_check_no_stop", res2["stop"] is False and res2["known"] == 10
          and res2["unknown"] == 1, str(res2))

    res3 = known_check.check("R1", [], ws.storage, 15)
    check("known_check_empty", res3["stop"] is False and res3["total"] == 0,
          str(res3))

    make_search_files(tmp)
    ids = known_check.ids_from_file(os.path.join(tmp, "r1_p1.json"))
    check("known_check_file", ids == ["101", "102", "103"], str(ids))


def test_cli(tmp):
    make_data_dir(tmp)
    ws = Workspace(user_id=1, data_dir=tmp)
    state = ws.storage.load_state()
    state["processed"]["R1"] = [str(i) for i in range(1, 21)]
    ws.storage.save_state(state)

    p = subprocess.run(
        [sys.executable, os.path.join(SCRIPTS_DIR, "known_check.py"),
         "--resume", "R1", "--ids", ",".join(str(i) for i in range(1, 21)),
         "--data-dir", tmp, "--json"],
        capture_output=True, text=True)
    try:
        out = json.loads(p.stdout)
    except Exception:
        out = {}
    check("known_check_cli_exit10", p.returncode == 10 and out.get("stop") is True,
          "rc=%s out=%s" % (p.returncode, p.stdout[:200]))

    p2 = subprocess.run(
        [sys.executable, os.path.join(SCRIPTS_DIR, "known_check.py"),
         "--resume", "R1", "--ids", "999,998", "--data-dir", tmp, "--json"],
        capture_output=True, text=True)
    try:
        out2 = json.loads(p2.stdout)
    except Exception:
        out2 = {}
    check("known_check_cli_exit0", p2.returncode == 0 and out2.get("stop") is False,
          "rc=%s out=%s" % (p2.returncode, p2.stdout[:200]))

    qf = os.path.join(tmp, "empty_queue.json")
    with open(qf, "w", encoding="utf-8") as f:
        json.dump([], f)
    p3 = subprocess.run(
        [sys.executable, os.path.join(SCRIPTS_DIR, "fetch_hh.py"),
         "--queue", qf, "--data-dir", tmp, "--json"],
        capture_output=True, text=True)
    try:
        out3 = json.loads(p3.stdout)
    except Exception:
        out3 = {}
    check("fetch_hh_cli_no_candidates",
          p3.returncode == 0 and out3.get("status") == "ok"
          and out3.get("summary", {}).get("candidates") == 0,
          "rc=%s out=%s" % (p3.returncode, p3.stdout[:200]))

    p4 = subprocess.run(
        [sys.executable, os.path.join(SCRIPTS_DIR, "fetch_hh.py"), "--json"],
        capture_output=True, text=True)
    try:
        out4 = json.loads(p4.stdout)
    except Exception:
        out4 = {}
    check("fetch_hh_cli_no_args_error", p4.returncode == 1
          and out4.get("status") == "error",
          "rc=%s out=%s" % (p4.returncode, p4.stdout[:200]))


def main():
    ap = argparse.ArgumentParser(description="Тесты core/fetch_hh.py / core/known_check.py")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    tmp = tempfile.mkdtemp(prefix="hh_test_fetch_")
    try:
        test_merge(tmp)
        test_load_queue(tmp)
        test_dedupe()
        test_build_candidates(tmp)
        test_process_html()
        test_count_details(tmp)
        test_known_check(tmp)
        test_cli(tmp)
    finally:
        pass

    if args.json:
        print(json.dumps({"passed": len(FAILURES) == 0,
                          "failures": FAILURES}, ensure_ascii=False))
    sys.exit(0 if not FAILURES else 1)


if __name__ == "__main__":
    main()
