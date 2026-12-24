#!/usr/bin/env python3
"""Мерж частей классификации LLM в единый JSON-массив (дедуп по id, порядок сохранён).

Части пишутся субагентами по одному файлу деталей; итоговый файл передаётся
в apply_triage.py --classified.

Запуск:
  python3 .scratch/vac/merge_classified.py <part1.json> [part2.json ...] --out PATH [--json]

Коды выхода: 0 = ок; 1 = ошибка (невалидный JSON / не массив).
"""
import argparse
import json
import sys


def main():
    ap = argparse.ArgumentParser(description="Мерж частей классификации LLM")
    ap.add_argument("parts", nargs="+", help="Файлы частей (JSON-массивы объектов)")
    ap.add_argument("--out", required=True, help="Итоговый JSON-массив")
    ap.add_argument("--json", action="store_true", help="Компактный JSON в stdout")
    args = ap.parse_args()

    merged, seen = [], set()
    errors = []
    for path in args.parts:
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, list):
                raise ValueError("ожидался JSON-массив")
        except Exception as e:
            errors.append("%s: %s" % (path, e))
            continue
        for c in data:
            if not isinstance(c, dict):
                errors.append("%s: элемент не объект" % path)
                continue
            vid = str(c.get("id", "")).strip()
            if not vid or vid in seen:
                continue
            seen.add(vid)
            merged.append(c)
    if errors:
        print(json.dumps({"status": "error", "summary": {"merged": len(merged)},
                          "errors": errors}, ensure_ascii=False))
        sys.exit(1)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(merged, f, ensure_ascii=False, indent=2)
    if args.json:
        print(json.dumps({"status": "ok", "summary": {"merged": len(merged),
                                                       "out": args.out},
                          "errors": []}, ensure_ascii=False))
    else:
        print("смержено: %d объектов -> %s" % (len(merged), args.out))


if __name__ == "__main__":
    main()
