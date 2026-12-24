"""Мерж частей классификации LLM в единый JSON-массив (шаг 2).

Части пишутся субагентами (по одному файлу на чанк); итоговый файл передаётся
в apply_triage --classified. Чистые функции без зависимости от хранилища.

Источники: позиционные файлы и/или --pattern (glob). Файлы сортируются по имени
(детерминированный порядок; дедуп по id — first wins).

Валидация объектов:
  - id обязателен (non-empty), иначе объект в skipped;
  - fit_score (если есть) — целое 1..10, иначе объект в skipped;
  - остальные поля (relevance, req_common, req_key, req_niche, important)
    опциональны, приводятся к строке.
Ошибки уровня файла (невалидный JSON / не массив) -> exit 1.
Ошибки уровня объекта -> список skipped (с причинами), exit 0.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys


def _s(v: object) -> str:
    """Привести к строке (None -> '')."""
    if v is None:
        return ""
    return str(v).strip()


def _valid_fit(v: object) -> bool:
    """fit_score: отсутствует (None/'') — ок; иначе целое 1..10."""
    if v is None or (isinstance(v, str) and v.strip() == ""):
        return True
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        return 1 <= v <= 10
    if isinstance(v, str):
        s = v.strip()
        return s.isdigit() and 1 <= int(s) <= 10
    return False


def collect_files(parts: list[str], pattern: str) -> list[str]:
    """Собирает и детерминированно сортирует список файлов (по имени, дедуп)."""
    files = list(parts)
    if pattern:
        files.extend(glob.glob(pattern))
    return sorted(set(files), key=lambda p: (os.path.basename(p), p))


def load_files(paths: list[str]) -> tuple[list[tuple[str, list]], list[str]]:
    """Читает файлы частей. Возвращает (datasets, file_errors).

    datasets: список (path, list); file_errors: список строк (ошибки уровня файла).
    """
    datasets: list[tuple[str, list]] = []
    file_errors: list[str] = []
    for path in paths:
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, list):
                raise ValueError("ожидался JSON-массив")
        except Exception as e:  # noqa: BLE001 - любая ошибка чтения -> file_error
            file_errors.append(f"{path}: {e}")
            continue
        datasets.append((path, data))
    return datasets, file_errors


def merge(datasets: list[tuple[str, list]]) -> tuple[list[dict], list[dict]]:
    """Мерж datasets (список (path, list)) -> (merged, skipped).

    Дедуп по id (first wins); валидация id (обязателен) и fit_score (1..10).
    """
    merged: list[dict] = []
    seen: set[str] = set()
    skipped: list[dict] = []
    for path, data in datasets:
        for c in data:
            if not isinstance(c, dict):
                skipped.append({"file": path, "reason": "элемент не объект"})
                continue
            vid = _s(c.get("id"))
            if not vid:
                skipped.append({"file": path, "reason": "нет id"})
                continue
            if vid in seen:
                continue  # дедуп: first wins
            if not _valid_fit(c.get("fit_score")):
                skipped.append({"file": path, "id": vid,
                                "reason": f"fit_score не целое 1..10: {c.get('fit_score')!r}"})
                continue
            seen.add(vid)
            obj = dict(c)
            obj["id"] = vid
            obj["req_common"] = _s(c.get("req_common"))
            obj["req_key"] = _s(c.get("req_key"))
            obj["req_niche"] = _s(c.get("req_niche"))
            obj["relevance"] = _s(c.get("relevance"))
            obj["important"] = _s(c.get("important"))
            if c.get("fit_score") is not None and _s(c.get("fit_score")) != "":
                obj["fit_score"] = _s(c.get("fit_score"))
            merged.append(obj)
    return merged, skipped


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Мерж частей классификации LLM")
    ap.add_argument("parts", nargs="*", help="Файлы частей (JSON-массивы объектов)")
    ap.add_argument("--pattern", default="",
                    help="Glob-паттерн файлов частей (напр. .scratch/vac/class_part_r1_*.json)")
    ap.add_argument("--out", required=True, help="Итоговый JSON-массив")
    ap.add_argument("--json", action="store_true", help="Компактный JSON в stdout")
    args = ap.parse_args(argv)

    files = collect_files(args.parts, args.pattern)
    if not files:
        print(json.dumps({"status": "error", "summary": {"merged": 0},
                          "errors": ["нет файлов: укажите части и/или --pattern"]},
                         ensure_ascii=False))
        return 1

    datasets, file_errors = load_files(files)
    if file_errors:
        print(json.dumps({"status": "error", "summary": {"merged": 0},
                          "errors": file_errors}, ensure_ascii=False))
        return 1

    merged, skipped = merge(datasets)

    out_dir = os.path.dirname(os.path.abspath(args.out))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(merged, f, ensure_ascii=False, indent=2)

    result = {"status": "ok",
              "summary": {"files": len(files), "merged": len(merged),
                          "skipped": len(skipped), "out": args.out},
              "skipped": skipped}
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print(f"смержено: {len(merged)} объектов из {len(files)} файлов -> "
              f"{args.out} (skipped: {len(skipped)})")
        for s in skipped:
            print(f"  skipped: {json.dumps(s, ensure_ascii=False)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
