"""Deterministic safety filter that runs BEFORE sending an application.

Checks (all must pass to allow):
  1. excluded_company     - company is NOT on the exclusion list in PROFILE
  2. existing_application - no prior application for this vacancy (or a legit reapplication)
  3. cooldown             - reapplication cooldown (config applications.reapply_cooldown_days)
  4. daily_limit          - today's application count below configured limit (optional)
  5. cycle_limit          - cycle application count below configured limit (optional)

Ядро — run_checks(vid, company, today, storage, cfg): чистая функция (Storage ABC),
используется также record_apply. Данные/профиль — через storage; конфиг — отдельно.
CLI — main(). Коды выхода: 0 = allowed, 1 = blocked or error.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, timedelta

from core.dates import parse_date
from core.models import DEFAULT_SOURCE
from core.profile import company_is_excluded
from core.storage.base import Storage
from core.workspace import Workspace


def run_checks(
    vid: str | None,
    company: str | None,
    today: date,
    storage: Storage,
    cfg: dict,
    source: str = DEFAULT_SOURCE,
) -> dict:
    """Все проверки гварда. today — datetime.date. Возвращает payload (dict).

    `source` — источник вакансии (ключ (source, id)); отклики/вакансии других
    источников с тем же id не учитываются."""
    vid = str(vid or "").strip()
    company = (company or "").strip()
    source = (source or DEFAULT_SOURCE).strip() or DEFAULT_SOURCE

    if not vid and not company:
        return {"status": "error", "summary": {},
                "errors": ["provide --vacancy-id and/or --company"]}

    vac_rows = storage.load_vacancies()
    app_rows = storage.load_applications()

    def _same_source(r: dict) -> bool:
        return (r.get("source") or DEFAULT_SOURCE).strip() == source

    # resolve company from vacancies if not provided
    if not company and vid:
        for r in vac_rows:
            if (r.get("id") or "").strip() == vid and _same_source(r):
                company = (r.get("компания") or "").strip()
                break

    checks: dict[str, dict] = {}

    # 1. excluded company
    if not company:
        checks["excluded_company"] = {
            "passed": False,
            "reason": "company unknown - pass --company to verify exclusion list",
        }
    else:
        entries = storage.load_excluded_companies()
        hit = company_is_excluded(company, entries)
        if hit:
            checks["excluded_company"] = {
                "passed": False,
                "reason": f"excluded company: {hit['name']} "
                          f"({hit.get('reason') or 'no reason'})",
            }
        else:
            checks["excluded_company"] = {"passed": True, "reason": None}

    # 2/3. existing application + cooldown (need vacancy id)
    if not vid:
        checks["existing_application"] = {"passed": True, "reason": "skipped: no --vacancy-id"}
        checks["cooldown"] = {"passed": True, "reason": "skipped: no --vacancy-id"}
    else:
        apps = [r for r in app_rows
                if (r.get("вакансия_id") or "").strip() == vid and _same_source(r)]
        cooldown = int(cfg.get("applications", {}).get("reapply_cooldown_days", 30))
        if not apps:
            checks["existing_application"] = {"passed": True, "reason": None}
            checks["cooldown"] = {"passed": True, "reason": None}
        else:
            dates = [d for d in (parse_date(a.get("дата")) for a in apps) if d]
            latest = max(dates) if dates else None
            rnb = None
            for r in vac_rows:
                if (r.get("id") or "").strip() == vid and _same_source(r):
                    rnb = parse_date(r.get("повтор_не_ранее"))
                    break
            cands: list[date] = []
            if latest:
                cands.append(latest + timedelta(days=cooldown))
            if rnb:
                cands.append(rnb)
            reapply_not_before = max(cands) if cands else None
            last_str = latest.isoformat() if latest else "unknown"
            if reapply_not_before and today < reapply_not_before:
                checks["existing_application"] = {
                    "passed": False,
                    "reason": f"already applied (last on {last_str})",
                }
                checks["cooldown"] = {
                    "passed": False,
                    "reason": f"cooldown: reapply not before {reapply_not_before.isoformat()}",
                }
            else:
                checks["existing_application"] = {
                    "passed": True,
                    "reason": f"reapplication allowed (last applied {last_str})",
                }
                checks["cooldown"] = {"passed": True, "reason": None}

    # 4/5. daily / cycle limits (optional)
    app_dates = [d for d in (parse_date(a.get("дата")) for a in app_rows) if d]

    daily_limit = cfg.get("applications", {}).get("daily_limit")
    if daily_limit is None:
        daily_limit = cfg.get("daily_limit")
    if daily_limit is not None:
        today_count = sum(1 for d in app_dates if d == today)
        if today_count >= int(daily_limit):
            checks["daily_limit"] = {
                "passed": False,
                "reason": f"daily limit reached ({today_count}/{int(daily_limit)} today)",
            }
        else:
            checks["daily_limit"] = {
                "passed": True,
                "reason": f"{today_count}/{int(daily_limit)} today",
            }
    else:
        checks["daily_limit"] = {"passed": True, "reason": "not configured"}

    cycle_days = int(cfg.get("cycle", {}).get("days", 7))
    cycle_limit = cfg.get("applications", {}).get("cycle_limit")
    if cycle_limit is None:
        cycle_limit = cfg.get("cycle_limit")
    if cycle_limit is not None:
        window_start = today - timedelta(days=cycle_days)
        cycle_count = sum(1 for d in app_dates if d >= window_start)
        if cycle_count >= int(cycle_limit):
            checks["cycle_limit"] = {
                "passed": False,
                "reason": f"cycle limit reached "
                          f"({cycle_count}/{int(cycle_limit)} in last {cycle_days}d)",
            }
        else:
            checks["cycle_limit"] = {
                "passed": True,
                "reason": f"{cycle_count}/{int(cycle_limit)} in last {cycle_days}d",
            }
    else:
        checks["cycle_limit"] = {"passed": True, "reason": "not configured"}

    blocked = [k for k, v in checks.items() if not v["passed"]]
    status = "blocked" if blocked else "ok"
    summary = {
        "vacancy_id": vid or None,
        "company": company or None,
        "date": today.isoformat(),
        "checks": checks,
        "blocked_by": blocked,
    }
    return {"status": status, "summary": summary, "errors": []}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Pre-application safety guard")
    ap.add_argument("--vacancy-id", default="")
    ap.add_argument("--company", default="")
    ap.add_argument("--date", default="", help="reference date YYYY-MM-DD (default today)")
    ap.add_argument("--data-dir", default=None, help="Каталог данных (по умолчанию <root>/data)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    today = parse_date(args.date) if args.date else date.today()
    if today is None:
        today = date.today()

    ws = Workspace(user_id=1, data_dir=args.data_dir)
    try:
        payload = run_checks(args.vacancy_id, args.company, today, ws.storage, ws.config)

        if args.json:
            print(json.dumps(payload, ensure_ascii=False))
        else:
            print(f"guard_check: {payload['status'].upper()}")
            for k, v in payload["summary"].get("checks", {}).items():
                mark = "PASS" if v["passed"] else "FAIL"
                extra = f" - {v['reason']}" if v.get("reason") else ""
                print(f"  [{mark}] {k}{extra}")
            if payload["summary"].get("blocked_by"):
                print(f"BLOCKED by: {', '.join(payload['summary']['blocked_by'])}")
            for e in payload["errors"]:
                print(f"ERROR: {e}")

        return 0 if payload["status"] == "ok" else 1
    finally:
        ws.close()


if __name__ == "__main__":
    sys.exit(main())
