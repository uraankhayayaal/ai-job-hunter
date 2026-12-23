#!/usr/bin/env python3
"""Утилита: просмотр JSON-файлов пайплайна.

Режимы:
  python3 scripts/dump_lines.py <файл.json> [start] [count]     # {"lines": [...]}
  python3 scripts/dump_lines.py <triage.json> --candidates      # таблица кандидатов
  python3 scripts/dump_lines.py <details.json> --details        # сводка деталей
"""
import json
import sys


def main():
    if len(sys.argv) < 2:
        print("usage: dump_lines.py <file.json> [start] [count] | "
              "<triage.json> --candidates | <details.json> --details")
        sys.exit(1)
    with open(sys.argv[1], encoding="utf-8") as f:
        data = json.load(f)

    if "--candidates" in sys.argv:
        for c in data.get("candidates", []):
            print("%s\t%d\t%s\t%s\t%s" % (
                c.get("id"), c.get("score", 0),
                (c.get("title") or "")[:60], (c.get("company") or "")[:30],
                ",".join(c.get("matched", []))[:50]))
        return

    if "--details" in sys.argv:
        items = data if isinstance(data, list) else data.get("items", [])
        for d in items:
            print("%s | %s | %s" % (d.get("id"), d.get("title"), d.get("company")))
            print("  salary: %s" % (d.get("salary") or "")[:70])
            print("  loc: %s | remote: %s" % ((d.get("loc") or "")[:50], d.get("remote")))
            print("  cond: %s" % (d.get("cond") or "")[:90])
            print("  req: %d | resp: %d | offer: %d | skills: %s" % (
                len(d.get("req") or ""), len(d.get("resp") or ""),
                len(d.get("offer") or ""), (d.get("skills") or "")[:60]))
        return

    lines = data.get("lines", [])
    start = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    count = int(sys.argv[3]) if len(sys.argv) > 3 else len(lines)
    for i in range(start, min(start + count, len(lines))):
        print(i, lines[i][:110])


if __name__ == "__main__":
    main()
