"""Динамика требований к вакансиям: анализ лога исследований (append-only).

Режет 3-слойные поля требований (треб_общие, треб_ключевые, треб_нишевые) по «;»,
нормализует токены и считает:
  - частоту требований по слоям (всего и по месяцам — динамика);
  - новые требования, появившиеся в более поздних месяцах (тренды).

Ядро — tokens/analyze/render_markdown: чистые функции (строки лога -> сводка/markdown).
CLI — main() (читает лог из Storage или файла, пишет markdown/stdout).
Коды выхода: 0 = ок; 1 = ошибка.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from collections import Counter, defaultdict

from core.workspace import Workspace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TIERS = [("треб_общие", "общие"), ("треб_ключевые", "ключевые"), ("треб_нишевые", "нишевые")]


def tokens(field: str) -> list[str]:
    """Токены требования: разбить по «;», убрать пустые и «—», нижний регистр."""
    out = []
    for part in (field or "").split(";"):
        t = part.strip()
        if t and t != "—":
            out.append(t.lower())
    return out


def analyze(rows: list[dict]) -> dict:
    """Чистая функция: строки лога исследований -> сводка (частоты, динамика, новые)."""
    if not rows:
        return {"events": 0, "unique_vacancies": 0, "period": {}, "tiers": {}, "monthly": {}}

    overall: dict[str, Counter] = {label: Counter() for _, label in TIERS}
    monthly: dict[str, defaultdict] = {label: defaultdict(Counter) for _, label in TIERS}
    ids: set[str] = set()
    dates: list[str] = []
    for r in rows:
        ids.add(r["id"])
        dates.append(r["дата"])
        month = r["дата"][:7]
        for key, label in TIERS:
            for t in tokens(r.get(key, "")):
                overall[label][t] += 1
                monthly[label][month][t] += 1

    months = sorted({r["дата"][:7] for r in rows})

    monthly_summary: dict[str, list[dict]] = {}
    for _, label in TIERS:
        seen: set[str] = set()
        entries = []
        for month in months:
            cnt = monthly[label].get(month)
            if not cnt:
                continue
            top = [t for t, _ in cnt.most_common(5)]
            new = [t for t in cnt if t not in seen]
            seen.update(cnt)
            entries.append({"month": month, "top": top, "new": new})
        monthly_summary[label] = entries

    return {
        "events": len(rows),
        "unique_vacancies": len(ids),
        "period": {"from": min(dates), "to": max(dates), "months": months},
        "tiers": {label: [[t, c] for t, c in overall[label].most_common(15)]
                  for _, label in TIERS},
        "monthly": monthly_summary,
    }


def render_markdown(summary: dict) -> str:
    """Сводка -> markdown (частоты по слоям + динамика по месяцам)."""
    if summary["events"] == 0:
        return "# Динамика требований к вакансиям\n\n- (лог пуст)\n"

    L = ["# Динамика требований к вакансиям\n"]
    L.append(f"- событий исследований: {summary['events']}")
    L.append(f"- уникальных вакансий: {summary['unique_vacancies']}")
    period = summary["period"]
    L.append(f"- период: {period['from']} … {period['to']} (месяцы: {', '.join(period['months'])})\n")

    for _, label in TIERS:
        L.append(f"## {label} — частота (всего)\n")
        tier = summary["tiers"].get(label, [])
        if not tier:
            L.append("- (пусто)")
        for t, c in tier[:15]:
            L.append(f"- {c}× {t}")
        L.append("")

    L.append("## Динамика по месяцам\n")
    for _, label in TIERS:
        L.append(f"### {label}\n")
        L.append("| месяц | топ требований | новые в этом месяце |")
        L.append("|---|---|---|")
        for entry in summary["monthly"].get(label, []):
            top = ", ".join(entry["top"])
            new = ", ".join(entry["new"]) if entry["new"] else "—"
            L.append(f"| {entry['month']} | {top} | {new} |")
        L.append("")

    return "\n".join(L)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Анализ динамики требований (лог исследований)")
    ap.add_argument("--log", default="",
                    help="Путь к лог-файлу (по умолчанию лог исследований из данных)")
    ap.add_argument("--out", default="", help="Записать markdown в файл (иначе stdout)")
    ap.add_argument("--data-dir", default=None, help="Каталог данных (по умолчанию <root>/data)")
    ap.add_argument("--json", action="store_true",
                    help="Вывести компактный JSON-контракт {status,summary,errors} в stdout")
    args = ap.parse_args(argv)

    ws = Workspace(user_id=1, data_dir=args.data_dir)
    try:
        try:
            if args.log:
                rows: list[dict] = []
                with open(args.log, newline="", encoding="utf-8") as fh:
                    for row in csv.DictReader(fh):
                        rows.append(row)
            else:
                rows = ws.storage.load_research()

            summary = analyze(rows)

            if args.out:
                out = os.path.abspath(args.out)
                os.makedirs(os.path.dirname(out), exist_ok=True)
                with open(out, "w", encoding="utf-8") as f:
                    f.write(render_markdown(summary) + "\n")

            if args.json:
                print(json.dumps({"status": "ok", "summary": summary, "errors": []},
                                 ensure_ascii=False))
            elif args.out:
                print(f"сохранено: {args.out}")
            else:
                if summary["events"] == 0:
                    print("лог пуст")
                else:
                    print(render_markdown(summary))
            return 0
        except Exception as e:
            if args.json:
                print(json.dumps({"status": "error", "summary": {},
                                  "errors": [f"{type(e).__name__}: {e}"]}, ensure_ascii=False))
                return 1
            raise
    finally:
        ws.close()


if __name__ == "__main__":
    sys.exit(main())
