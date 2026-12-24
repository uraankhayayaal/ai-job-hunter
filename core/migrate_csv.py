"""Импорт персональных CSV (data/*.csv) в Postgres (SQL-бэкенд core).

Одноразовая миграция: читает данные через CsvStorage, пишет через SqlStorage.
Идиотентична для vacancies/applications/state/profile (replace/upsert);
research — append только если целевая таблица пуста (защита от дублей при повторе).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from core.workspace import Workspace


def _db_url_from_env() -> str | None:
    """Собрать Postgres URL из env POSTGRES_* (None, если не заданы все)."""
    host = os.environ.get("POSTGRES_HOST")
    port = os.environ.get("POSTGRES_PORT", "5432")
    user = os.environ.get("POSTGRES_USER")
    pwd = os.environ.get("POSTGRES_PASSWORD")
    db = os.environ.get("POSTGRES_DB")
    if not (host and user and pwd and db):
        return None
    return f"postgresql+psycopg://{user}:{pwd}@{host}:{port}/{db}"


def _read_profile_raw(data_dir: Path) -> str:
    p = data_dir / "PROFILE.md"
    if p.exists():
        return p.read_text(encoding="utf-8")
    return ""


def import_csv_to_sql(
    data_dir: str | Path,
    db_url: str | None,
    user_id: int,
    *,
    dry_run: bool = False,
) -> dict:
    """Прочитать data/*.csv и записать в Postgres (user_id). Возвращает отчёт.

    dry_run не требует подключения к БД (только чтение CSV и подсчёт);
    тогда db_url может быть None.
    """
    data_dir = Path(data_dir)
    csv_ws = Workspace(user_id=user_id, data_dir=data_dir)
    try:
        csv = csv_ws.storage
        vac = csv.load_vacancies()
        app = csv.load_applications()
        res = csv.load_research()
        state = csv.load_state()
        excluded = csv.load_excluded_companies()
        hashes = csv.load_resume_hashes()
        raw = _read_profile_raw(data_dir)

        report: dict = {
            "user_id": user_id,
            "dry_run": dry_run,
            "data_dir": str(data_dir),
            "counts": {
                "vacancies": len(vac),
                "applications": len(app),
                "research": len(res),
                "state_processed": sum(len(v) for v in state.get("processed", {}).values()),
                "excluded_companies": len(excluded),
                "resume_hashes": len(hashes),
            },
        }

        if dry_run:
            report["written"] = False
            return report

        if not db_url:
            raise ValueError("db_url обязателен для записи (dry_run=False)")

        sql_ws = Workspace(user_id=user_id, db_url=db_url)
        try:
            sql = sql_ws.storage

            # research: append только если цель пуста (защита от дублей при повторе)
            existing_research = sql.load_research()
            research_imported = 0
            if not existing_research:
                for ev in res:
                    sql.append_research_event(ev)
                research_imported = len(res)

            sql.save_vacancies(vac)
            sql.save_applications(app)
            sql.save_state(state)
            sql.save_profile(excluded, hashes, raw)

            report["research_imported"] = research_imported
            report["research_skipped_existing"] = len(existing_research)
            report["written"] = True
            return report
        finally:
            sql_ws.close()
    finally:
        csv_ws.close()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Импорт персональных CSV в Postgres")
    ap.add_argument(
        "--data-dir", default="data",
        help="Каталог с data/*.csv (по умолчанию ./data)",
    )
    ap.add_argument("--db-url", default=None, help="Postgres URL (или из env POSTGRES_*)")
    ap.add_argument("--user-id", type=int, default=1, help="user_id в SQL (по умолчанию 1)")
    ap.add_argument("--dry-run", action="store_true", help="Только подсчёт, без записи")
    ap.add_argument("--json", action="store_true", help="Вывод отчёта в JSON")
    args = ap.parse_args(argv)

    db_url = args.db_url or _db_url_from_env()
    if not db_url and not args.dry_run:
        print("нужен --db-url или env POSTGRES_HOST/USER/PASSWORD/DB", file=sys.stderr)
        return 2

    report = import_csv_to_sql(args.data_dir, db_url, args.user_id, dry_run=args.dry_run)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        c = report["counts"]
        mode = "dry-run" if report["dry_run"] else "запись"
        print(f"режим: {mode}, user_id={report['user_id']}")
        print(
            f"vacancies: {c['vacancies']}, applications: {c['applications']}, "
            f"research: {c['research']}, state: {c['state_processed']}, "
            f"excluded: {c['excluded_companies']}, hashes: {c['resume_hashes']}"
        )
        if not report["dry_run"]:
            print(
                f"research imported: {report.get('research_imported', 0)} "
                f"(skipped existing: {report.get('research_skipped_existing', 0)})"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
