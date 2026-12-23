#!/usr/bin/env python3
"""Deterministic safety filter that runs BEFORE sending an application.

Checks (all must pass to allow):
  1. excluded_company     - company is NOT on the exclusion list in data/PROFILE.md
  2. existing_application - no prior application for this vacancy (or a legit reapplication)
  3. cooldown             - reapplication cooldown (config applications.reapply_cooldown_days) elapsed
  4. daily_limit          - today's application count below configured limit (optional)
  5. cycle_limit          - cycle application count below configured limit (optional)

Exit 0 = allowed, exit 1 = blocked or error.
With --json prints: {"status": "ok"|"blocked"|"error", "summary": {...}, "errors": [...]}

Ядро — run_checks(vid, company, today, data_dir, cfg): чистая функция,
используется также record_apply.py. Данные/профиль/конфиг — через storage.py.
"""
import argparse
import json
import os
import sys
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import storage


def run_checks(vid, company, today, data_dir, cfg):
    """Все проверки гварда. today — datetime.date. Возвращает payload (dict)."""
    vid = str(vid or "").strip()
    company = (company or "").strip()

    if not vid and not company:
        return {"status": "error", "summary": {},
                "errors": ["provide --vacancy-id and/or --company"]}

    vac_rows = storage.load_vacancies(data_dir)
    app_rows = storage.load_applications(data_dir)

    # resolve company from vacancies.csv if not provided
    if not company and vid:
        for r in vac_rows:
            if (r.get("id") or "").strip() == vid:
                company = (r.get("компания") or "").strip()
                break

    checks = {}

    # 1. excluded company
    if not company:
        checks["excluded_company"] = {
            "passed": False,
            "reason": "company unknown - pass --company to verify exclusion list",
        }
    else:
        entries = storage.load_excluded_companies(
            os.path.join(data_dir, "PROFILE.md"))
        hit = storage.company_is_excluded(company, entries)
        if hit:
            checks["excluded_company"] = {
                "passed": False,
                "reason": "excluded company: %s (%s)" % (hit["name"], hit["reason"] or "no reason"),
            }
        else:
            checks["excluded_company"] = {"passed": True, "reason": None}

    # 2/3. existing application + cooldown (need vacancy id)
    if not vid:
        checks["existing_application"] = {"passed": True, "reason": "skipped: no --vacancy-id"}
        checks["cooldown"] = {"passed": True, "reason": "skipped: no --vacancy-id"}
    else:
        apps = [r for r in app_rows if (r.get("вакансия_id") or "").strip() == vid]
        cooldown = int(cfg.get("applications", {}).get("reapply_cooldown_days", 30))
        if not apps:
            checks["existing_application"] = {"passed": True, "reason": None}
            checks["cooldown"] = {"passed": True, "reason": None}
        else:
            dates = [d for d in (storage.parse_date(a.get("дата")) for a in apps) if d]
            latest = max(dates) if dates else None
            rnb = None
            for r in vac_rows:
                if (r.get("id") or "").strip() == vid:
                    rnb = storage.parse_date(r.get("повтор_не_ранее"))
                    break
            cands = []
            if latest:
                cands.append(latest + timedelta(days=cooldown))
            if rnb:
                cands.append(rnb)
            reapply_not_before = max(cands) if cands else None
            last_str = latest.isoformat() if latest else "unknown"
            if reapply_not_before and today < reapply_not_before:
                checks["existing_application"] = {
                    "passed": False,
                    "reason": "already applied (last on %s)" % last_str,
                }
                checks["cooldown"] = {
                    "passed": False,
                    "reason": "cooldown: reapply not before %s" % reapply_not_before.isoformat(),
                }
            else:
                checks["existing_application"] = {
                    "passed": True,
                    "reason": "reapplication allowed (last applied %s)" % last_str,
                }
                checks["cooldown"] = {"passed": True, "reason": None}

    # 4/5. daily / cycle limits (optional)
    app_dates = [d for d in (storage.parse_date(a.get("дата")) for a in app_rows) if d]

    daily_limit = cfg.get("applications", {}).get("daily_limit")
    if daily_limit is None:
        daily_limit = cfg.get("daily_limit")
    if daily_limit is not None:
        today_count = sum(1 for d in app_dates if d == today)
        if today_count >= int(daily_limit):
            checks["daily_limit"] = {
                "passed": False,
                "reason": "daily limit reached (%d/%d today)" % (today_count, int(daily_limit)),
            }
        else:
            checks["daily_limit"] = {
                "passed": True,
                "reason": "%d/%d today" % (today_count, int(daily_limit)),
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
                "reason": "cycle limit reached (%d/%d in last %dd)" % (cycle_count, int(cycle_limit), cycle_days),
            }
        else:
            checks["cycle_limit"] = {
                "passed": True,
                "reason": "%d/%d in last %dd" % (cycle_count, int(cycle_limit), cycle_days),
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


def main():
    ap = argparse.ArgumentParser(description="Pre-application safety guard")
    ap.add_argument("--vacancy-id", default="")
    ap.add_argument("--company", default="")
    ap.add_argument("--date", default="", help="reference date YYYY-MM-DD (default today)")
    ap.add_argument("--data-dir", default=storage.DATA_DIR)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    today = storage.parse_date(args.date) if args.date else date.today()
    if today is None:
        today = date.today()

    payload = run_checks(args.vacancy_id, args.company, today,
                         args.data_dir, storage.load_config())

    if args.json:
        print(json.dumps(payload, ensure_ascii=False))
    else:
        print("guard_check: %s" % payload["status"].upper())
        for k, v in payload["summary"].get("checks", {}).items():
            mark = "PASS" if v["passed"] else "FAIL"
            extra = (" - " + v["reason"]) if v.get("reason") else ""
            print("  [%s] %s%s" % (mark, k, extra))
        if payload["summary"].get("blocked_by"):
            print("BLOCKED by: %s" % ", ".join(payload["summary"]["blocked_by"]))
        for e in payload["errors"]:
            print("ERROR: %s" % e)

    sys.exit(0 if payload["status"] == "ok" else 1)


if __name__ == "__main__":
    main()
