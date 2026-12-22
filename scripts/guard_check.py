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
"""
import argparse
import csv
import json
import os
import re
import sys
from datetime import date, datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
CONFIG = os.path.join(ROOT, "config.json")
PROFILE = os.path.join(DATA, "PROFILE.md")
VACANCIES = os.path.join(DATA, "vacancies.csv")
APPLICATIONS = os.path.join(DATA, "applications.csv")

STOPWORDS = {
    "ооо", "оао", "зао", "пао", "нко", "ип", "гк", "группа", "групп",
    "компания", "комп", "фирма", "холдинг", "центр", "лаб", "лаборатория",
    "digital", "софт", "айти", "ит", "и", "в", "на", "для", "с", "со",
    "из", "по", "о", "об", "или", "а", "но", "не", "при", "к", "у",
}


def norm_company(name):
    s = (name or "").lower().strip()
    s = re.sub(r"[^a-zа-яё0-9]+", " ", s)
    return s.strip()


def core_tokens(name):
    s = norm_company(name)
    if not s:
        return []
    return [t for t in s.split() if t not in STOPWORDS]


def employer_id_of(text):
    m = re.findall(r"\d{5,}", text or "")
    return m[0] if m else ""


def load_config():
    try:
        with open(CONFIG, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def read_csv(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def parse_date(s):
    s = (s or "").strip()
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    return None


def load_excluded():
    """Parse the '## Исключённые компании' section of PROFILE.md.
    Returns a list of (name, id, reason, since)."""
    entries = []
    if not os.path.exists(PROFILE):
        return entries
    with open(PROFILE, encoding="utf-8") as f:
        text = f.read()
    m = re.search(
        r"^##\s*Исключённые компании[^\n]*\n(.*?)(?=^##\s|\Z)",
        text, re.M | re.S,
    )
    if not m:
        return entries
    for line in m.group(1).splitlines():
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) < 2:
            continue
        first = cells[0].lower()
        if first in ("компания", "company") or set(cells[0]) <= set("-: "):
            continue
        name = cells[0]
        eid = cells[1]
        reason = cells[2] if len(cells) > 2 else ""
        since = cells[3] if len(cells) > 3 else ""
        entries.append((name, eid, reason, since))
    return entries


def company_is_excluded(company, entries):
    """Return the matched exclusion entry, or None."""
    if not company:
        return None
    c = norm_company(company)
    cid = employer_id_of(company)
    for (name, eid, reason, since) in entries:
        n = norm_company(name)
        if not n:
            continue
        if c == n:
            return (name, eid, reason, since)
        if c in n or n in c:
            return (name, eid, reason, since)
        ct, nt = set(core_tokens(company)), set(core_tokens(name))
        if ct and nt and (ct <= nt or nt <= ct):
            return (name, eid, reason, since)
        if cid and eid and cid == str(eid).strip():
            return (name, eid, reason, since)
    return None


def main():
    ap = argparse.ArgumentParser(description="Pre-application safety guard")
    ap.add_argument("--vacancy-id", default="")
    ap.add_argument("--company", default="")
    ap.add_argument("--date", default="", help="reference date YYYY-MM-DD (default today)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    vid = (args.vacancy_id or "").strip()
    company = (args.company or "").strip()
    errors = []

    if not vid and not company:
        payload = {"status": "error", "summary": {},
                   "errors": ["provide --vacancy-id and/or --company"]}
        if args.json:
            print(json.dumps(payload, ensure_ascii=False))
        else:
            print("ERROR: provide --vacancy-id and/or --company")
        sys.exit(1)

    today = parse_date(args.date) if args.date else date.today()
    if today is None:
        today = date.today()

    cfg = load_config()
    vac_rows = read_csv(VACANCIES)
    app_rows = read_csv(APPLICATIONS)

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
        hit = company_is_excluded(company, load_excluded())
        if hit:
            checks["excluded_company"] = {
                "passed": False,
                "reason": "excluded company: %s (%s)" % (hit[0], hit[2] or "no reason"),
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
            dates = [d for d in (parse_date(a.get("дата")) for a in apps) if d]
            latest = max(dates) if dates else None
            rnb = None
            for r in vac_rows:
                if (r.get("id") or "").strip() == vid:
                    rnb = parse_date(r.get("повтор_не_ранее"))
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

    # 4/5. daily / cycle limits (optional, need vacancy id for counting context)
    app_dates = [d for d in (parse_date(a.get("дата")) for a in app_rows) if d]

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
    payload = {"status": status, "summary": summary, "errors": errors}

    if args.json:
        print(json.dumps(payload, ensure_ascii=False))
    else:
        print("guard_check: %s" % status.upper())
        for k, v in checks.items():
            mark = "PASS" if v["passed"] else "FAIL"
            extra = (" - " + v["reason"]) if v.get("reason") else ""
            print("  [%s] %s%s" % (mark, k, extra))
        if blocked:
            print("BLOCKED by: %s" % ", ".join(blocked))

    sys.exit(0 if status == "ok" else 1)


if __name__ == "__main__":
    main()
