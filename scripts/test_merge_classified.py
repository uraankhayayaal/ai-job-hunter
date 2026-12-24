#!/usr/bin/env python3
"""Детерминированные тесты core/merge_classified.py (без сети).

Проверяет:
  - _valid_fit: int/str 1..10 ok, bool/float/вне диапазона -> False, пусто -> True;
  - merge: дедуп по id (first wins), валидация id/fit_score, skipped;
  - collect_files: glob + сортировка по имени, дедуп;
  - CLI: exit 0 (ok/skipped), exit 1 (file error / нет файлов).
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import merge_classified as mc  # noqa: E402

SCRIPT = os.path.abspath(mc.__file__)


def check(cond, msg):
    if not cond:
        print("FAIL: %s" % msg)
        sys.exit(1)
    print("ok: %s" % msg)


def write(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)


def run(args):
    return subprocess.run([sys.executable, SCRIPT] + args,
                          capture_output=True, text=True)


def test_valid_fit():
    check(mc._valid_fit(9) is True, "fit 9 (int) ok")
    check(mc._valid_fit("7") is True, "fit '7' (str) ok")
    check(mc._valid_fit(None) is True, "fit None (отсутствует) ok")
    check(mc._valid_fit("") is True, "fit '' (пусто) ok")
    check(mc._valid_fit(0) is False, "fit 0 -> False")
    check(mc._valid_fit(11) is False, "fit 11 -> False")
    check(mc._valid_fit(True) is False, "fit True (bool) -> False")
    check(mc._valid_fit(9.5) is False, "fit 9.5 (float) -> False")
    check(mc._valid_fit("abc") is False, "fit 'abc' -> False")


def test_merge():
    ds = [
        ("a.json", [
            {"id": "1", "relevance": "высокая", "fit_score": 9,
             "req_common": "Go", "req_key": "LLM", "req_niche": "MCP",
             "important": "финтех"},
            {"id": "2", "relevance": "низкая", "fit_score": 2},
        ]),
        ("b.json", [
            {"id": "2", "relevance": "СРЕДНЯЯ", "fit_score": 5},  # дубль
            {"id": "3", "relevance": "средняя", "fit_score": "7"},
            {"relevance": "высокая"},          # нет id
            {"id": "4", "fit_score": 15},      # вне диапазона
            "не-объект",
        ]),
    ]
    merged, skipped = mc.merge(ds)
    check([m["id"] for m in merged] == ["1", "2", "3"], "дедуп first wins + порядок")
    m2 = next(m for m in merged if m["id"] == "2")
    check(m2["relevance"] == "низкая" and m2["fit_score"] == "2",
          "id=2 из первой части (fit_score нормализован к строке)")
    m3 = next(m for m in merged if m["id"] == "3")
    check(m3["fit_score"] == "7", "fit_score str '7' сохранён")
    check(len(skipped) == 3, "skipped=3 (нет id, fit 15, не-объект)")


def test_collect_files():
    d = tempfile.mkdtemp(prefix="merge_cf_")
    try:
        p1 = os.path.join(d, "a.json")
        p2 = os.path.join(d, "b.json")
        write(p1, [])
        write(p2, [])
        files = mc.collect_files([], os.path.join(d, "*.json"))
        check(files == [p1, p2], "glob + сортировка по имени")
        files2 = mc.collect_files([p2, p1], "")
        check(files2 == [p1, p2], "позиционные: дедуп + сортировка")
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_cli():
    d = tempfile.mkdtemp(prefix="merge_cli_")
    try:
        out = os.path.join(d, "merged.json")
        parts = os.path.join(d, "parts")
        os.makedirs(parts)
        write(os.path.join(parts, "a.json"),
              [{"id": "1", "relevance": "высокая", "fit_score": 9}])
        write(os.path.join(parts, "b.json"),
              [{"id": "2", "fit_score": 3}, {"id": "2", "fit_score": 8}])

        r = run(["--pattern", os.path.join(parts, "*.json"), "--out", out, "--json"])
        check(r.returncode == 0, "CLI exit 0 (ok)")
        res = json.loads(r.stdout)
        check(res["status"] == "ok", "CLI status=ok")
        merged = json.load(open(out, encoding="utf-8"))
        check([m["id"] for m in merged] == ["1", "2"], "CLI merged ids (1,2)")

        # file error -> exit 1
        bad = os.path.join(d, "bad.json")
        with open(bad, "w", encoding="utf-8") as f:
            f.write("{не json")
        r2 = run([bad, "--out", out])
        check(r2.returncode == 1, "CLI exit 1 (невалидный JSON)")
        check(json.loads(r2.stdout)["status"] == "error", "CLI status=error")

        # не массив -> exit 1
        notlist = os.path.join(d, "notlist.json")
        write(notlist, {"id": "x"})
        r3 = run([notlist, "--out", out])
        check(r3.returncode == 1, "CLI exit 1 (не массив)")

        # нет файлов -> exit 1
        r4 = run(["--pattern", os.path.join(d, "nomatch_*.json"), "--out", out])
        check(r4.returncode == 1, "CLI exit 1 (нет файлов)")
    finally:
        shutil.rmtree(d, ignore_errors=True)


def main():
    test_valid_fit()
    test_merge()
    test_collect_files()
    test_cli()
    print("\nOK: все проверки merge_classified пройдены")


if __name__ == "__main__":
    main()
