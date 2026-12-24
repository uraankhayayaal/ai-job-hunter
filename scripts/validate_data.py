#!/usr/bin/env python3
"""Validate integrity of data/*.csv files.

Blocking errors (exit 1):
  - required columns missing from the header
  - composite key duplicates
  - date columns that don't parse (YYYY-MM-DD / DD.MM.YYYY / DD/MM/YYYY)
  - url columns that don't look like http(s) links

Non-blocking warnings (reported, still exit 0):
  - empty required-nonempty cells (e.g. pool vacancies not yet researched)

Exit 0 = no blocking errors, exit 1 = blocking errors (or unreadable file).
With --json prints: {"status": "ok"|"invalid"|"error", "summary": {...},
                     "errors": [...], "warnings": [...]}
"""
import argparse
import csv
import json
import os
import re
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")

DATE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}|\d{2}[./]\d{2}[./]\d{4})$")
URL_RE = re.compile(r"^https?://\S+$")

SCHEMAS = {
    "vacancies.csv": {
        "required": [
            "id", "резюме", "найдено", "исследовано", "компания", "вакансия",
            "url", "вилка", "формат", "релевантность", "fit_score", "важное",
            "треб_общие", "треб_ключевые", "треб_нишевые", "статус", "топ10",
            "отклик", "повтор_не_ранее", "примечания",
        ],
        "key": ["id", "резюме"],
        "date_cols": ["найдено", "исследовано", "повтор_не_ранее"],
        "url_cols": ["url"],
        "required_nonempty": ["id", "резюме", "компания", "вакансия", "статус"],
    },
    "applications.csv": {
        "required": [
            "вакансия_id", "резюме", "дата", "компания", "вакансия",
            "гипотеза", "кастомизация", "статус", "примечания",
        ],
        # reapplications repeat (вакансия_id, резюме) on a later date,
        # so the full key includes дата
        "key": ["вакансия_id", "резюме", "дата"],
        "date_cols": ["дата"],
        "url_cols": [],
        "required_nonempty": ["вакансия_id", "резюме", "дата", "статус"],
    },
    "vacancies_research.csv": {
        "required": [
            "дата", "id", "резюме", "компания", "вакансия",
            "треб_общие", "треб_ключевые", "треб_нишевые",
            "вилка", "формат", "релевантность", "топ10",
        ],
        "key": None,  # append-only log: no uniqueness constraint
        "date_cols": ["дата"],
        "url_cols": [],
        "required_nonempty": ["дата", "id", "резюме", "компания", "вакансия"],
    },
}


def parse_date(s):
    s = (s or "").strip()
    if not s:
        return True  # empty allowed
    if not DATE_RE.match(s):
        return False
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y"):
        try:
            datetime.strptime(s, fmt)
            return True
        except ValueError:
            pass
    return False


def validate_file(fname, schema, data_dir=DATA):
    """Return (row_count, errors, warnings)."""
    errors = []
    warnings = []
    path = os.path.join(data_dir, fname)
    if not os.path.exists(path):
        return 0, ["%s: file not found" % fname], []
    try:
        with open(path, encoding="utf-8") as f:
            reader = csv.DictReader(f)
            header = reader.fieldnames or []
            rows = list(reader)
    except Exception as e:
        return 0, ["%s: unreadable: %s" % (fname, e)], []

    missing_cols = [c for c in schema["required"] if c not in header]
    for c in missing_cols:
        errors.append("%s: missing column '%s'" % (fname, c))

    seen = {}
    for i, row in enumerate(rows, start=2):  # line numbers (header = line 1)
        # required nonempty -> warning (pool rows may legitimately be empty)
        for c in schema["required_nonempty"]:
            if c in header and not (row.get(c) or "").strip():
                warnings.append("%s line %d: empty field '%s'" % (fname, i, c))
        # dates
        for c in schema["date_cols"]:
            if c in header and not parse_date(row.get(c)):
                errors.append("%s line %d: invalid date '%s' in '%s'"
                              % (fname, i, (row.get(c) or "").strip(), c))
        # urls
        for c in schema["url_cols"]:
            v = (row.get(c) or "").strip()
            if v and not URL_RE.match(v):
                errors.append("%s line %d: invalid url '%s' in '%s'" % (fname, i, v, c))
        # key uniqueness
        key = schema.get("key")
        if key:
            kvals = tuple((row.get(c) or "").strip() for c in key)
            if any(not v for v in kvals):
                continue  # empties already reported via required_nonempty
            k = "|".join(kvals)
            if k in seen:
                errors.append("%s line %d: duplicate key %s=%s (first at line %d)"
                              % (fname, i, "+".join(key), k, seen[k]))
            else:
                seen[k] = i
    return len(rows), errors, warnings


def main():
    ap = argparse.ArgumentParser(description="Validate data/*.csv integrity")
    ap.add_argument("--files", nargs="*", default=None,
                    help="subset of files to check (default: all schemas)")
    ap.add_argument("--data-dir", default=DATA,
                    help="directory containing the CSV files (default: data/)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    files = args.files if args.files else list(SCHEMAS.keys())
    all_errors = []
    all_warnings = []
    summary = {}
    fatal = False

    for fname in files:
        schema = SCHEMAS.get(fname)
        if schema is None:
            all_errors.append("unknown file '%s' (known: %s)"
                              % (fname, ", ".join(SCHEMAS.keys())))
            summary[fname] = {"rows": 0, "errors": 1, "warnings": 0}
            fatal = True
            continue
        n, errs, warns = validate_file(fname, schema, args.data_dir)
        summary[fname] = {"rows": n, "errors": len(errs), "warnings": len(warns)}
        all_errors.extend(errs)
        all_warnings.extend(warns)

    status = "error" if fatal else ("ok" if not all_errors else "invalid")
    payload = {
        "status": status,
        "summary": {
            "files_checked": len(files),
            "total_errors": len(all_errors),
            "total_warnings": len(all_warnings),
            "per_file": summary,
        },
        "errors": all_errors,
        "warnings": all_warnings,
    }

    if args.json:
        print(json.dumps(payload, ensure_ascii=False))
    else:
        for fname in files:
            info = summary.get(fname, {})
            mark = "OK " if info.get("errors", 0) == 0 else "FAIL"
            print("[%s] %s: %d rows, %d errors, %d warnings"
                  % (mark, fname, info.get("rows", 0),
                     info.get("errors", 0), info.get("warnings", 0)))
        for e in all_errors:
            print("  ERROR: " + e)
        for w in all_warnings:
            print("  warn:  " + w)
        print("validate_data: %s (%d errors, %d warnings)"
              % (status.upper(), len(all_errors), len(all_warnings)))

    sys.exit(0 if status == "ok" else 1)


if __name__ == "__main__":
    main()
