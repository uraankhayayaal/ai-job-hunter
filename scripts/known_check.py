#!/usr/bin/env python3
"""Early exit для поиска по резюме: сколько ID со страницы уже в state.json.

Поиск (extract_search.js, браузер) сохраняет страницы в .scratch/vac/r{N}_p{M}.json.
После каждой страницы вызвать этот скрипт: если большинство ID со страницы уже
обработаны (known >= threshold), остальные страницы почти наверняка тоже known —
остановить пагинацию (early exit). Порог: config.json search.early_exit_known_threshold
(по умолчанию 15).

Запуск:
  python3 scripts/known_check.py --resume R1 --ids 123,456,789 --json
  python3 scripts/known_check.py --resume R1 --file .scratch/vac/r1_p3.json --json
Вывод (--json): {"status","resume","total","known","unknown","threshold","stop"}
Коды выхода: 0 = продолжить (stop=false); 10 = стоп (stop=true); 1 = ошибка.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import storage

DEFAULT_THRESHOLD = 15


def ids_from_file(path):
    """ID из JSON страницы поиска (r{N}_p{M}.json: {"items": [{"id": ...}]})."""
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    return [str(it.get("id", "")).strip() for it in data.get("items", [])
            if str(it.get("id", "")).strip()]


def check(resume, ids, data_dir, threshold):
    """Сколько из ids уже в state.json processed[resume]. Дедуп с сохранением порядка."""
    known_set = set(storage.load_state(data_dir)["processed"].get(resume, []))
    uniq, seen = [], set()
    for vid in ids:
        vid = str(vid).strip()
        if vid and vid not in seen:
            seen.add(vid)
            uniq.append(vid)
    known = sum(1 for v in uniq if v in known_set)
    return {
        "resume": resume,
        "total": len(uniq),
        "known": known,
        "unknown": len(uniq) - known,
        "threshold": threshold,
        "stop": bool(uniq) and known >= threshold,
    }


def main():
    ap = argparse.ArgumentParser(description="Early exit: known ID на странице поиска")
    ap.add_argument("--resume", choices=["R1", "R2"], required=True)
    ap.add_argument("--ids", default="", help="Список ID через запятую")
    ap.add_argument("--file", default="", help="JSON страницы поиска (r{N}_p{M}.json)")
    ap.add_argument("--threshold", type=int, default=0,
                    help="Порог known (config search.early_exit_known_threshold)")
    ap.add_argument("--data-dir", default=storage.DATA_DIR)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    ids = []
    if args.ids:
        ids = [x for x in args.ids.split(",")]
    elif args.file:
        try:
            ids = ids_from_file(args.file)
        except Exception as e:
            print(json.dumps({"status": "error",
                              "errors": ["ошибка чтения %s: %s" % (args.file, e)]},
                             ensure_ascii=False))
            sys.exit(1)
    if not ids:
        print(json.dumps({"status": "error", "errors": ["нужен --ids или --file"]},
                         ensure_ascii=False))
        sys.exit(1)

    cfg = storage.load_config().get("search", {})
    threshold = args.threshold or cfg.get("early_exit_known_threshold", DEFAULT_THRESHOLD)
    res = check(args.resume, ids, args.data_dir, threshold)
    res["status"] = "ok"
    print(json.dumps(res, ensure_ascii=False))
    sys.exit(10 if res["stop"] else 0)


if __name__ == "__main__":
    main()
