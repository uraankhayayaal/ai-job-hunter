"""Early exit для поиска по резюме: сколько ID со страницы уже в state.

Поиск (extract_search.js, браузер) сохраняет страницы в .scratch/vac/r{N}_p{M}.json.
После каждой страницы вызвать этот модуль: если большинство ID со страницы уже
обработаны (known >= threshold), остальные страницы почти наверняка тоже known —
остановить пагинацию (early exit). Порог: config.json search.early_exit_known_threshold
(по умолчанию 15).

Логика — чистая функция check(resume, ids, storage, threshold); CLI — main().
Коды выхода: 0 = продолжить (stop=false); 10 = стоп (stop=true); 1 = ошибка.
"""
from __future__ import annotations

import argparse
import json
import sys

from core.storage.base import Storage
from core.workspace import Workspace

DEFAULT_THRESHOLD = 15


def ids_from_file(path: str) -> list[str]:
    """ID из JSON страницы поиска (r{N}_p{M}.json: {"items": [{"id": ...}]})."""
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    return [str(it.get("id", "")).strip() for it in data.get("items", [])
            if str(it.get("id", "")).strip()]


def check(resume: str, ids: list[str], storage: Storage, threshold: int) -> dict:
    """Сколько из ids уже в state processed[resume]. Дедуп с сохранением порядка."""
    known_set = set(storage.load_state()["processed"].get(resume, []))
    uniq: list[str] = []
    seen: set[str] = set()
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


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Early exit: known ID на странице поиска")
    ap.add_argument("--resume", choices=["R1", "R2"], required=True)
    ap.add_argument("--ids", default="", help="Список ID через запятую")
    ap.add_argument("--file", default="", help="JSON страницы поиска (r{N}_p{M}.json)")
    ap.add_argument("--threshold", type=int, default=0,
                    help="Порог known (config search.early_exit_known_threshold)")
    ap.add_argument("--data-dir", default=None, help="Каталог данных (по умолчанию <root>/data)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    ws = Workspace(user_id=1, data_dir=args.data_dir)
    try:
        ids: list[str] = []
        if args.ids:
            ids = [x for x in args.ids.split(",")]
        elif args.file:
            try:
                ids = ids_from_file(args.file)
            except Exception as e:  # noqa: BLE001 - ошибка чтения файла
                print(json.dumps({"status": "error",
                                   "errors": [f"ошибка чтения {args.file}: {e}"]},
                                 ensure_ascii=False))
                return 1
        if not ids:
            print(json.dumps({"status": "error", "errors": ["нужен --ids или --file"]},
                             ensure_ascii=False))
            return 1

        cfg = ws.config.get("search", {})
        threshold = args.threshold or cfg.get("early_exit_known_threshold", DEFAULT_THRESHOLD)
        res = check(args.resume, ids, ws.storage, threshold)
        res["status"] = "ok"
        print(json.dumps(res, ensure_ascii=False))
        return 10 if res["stop"] else 0
    finally:
        ws.close()


if __name__ == "__main__":
    sys.exit(main())
