#!/usr/bin/env python3
"""
Генерация статистики поиска работы -> data/stats.md.

Детерминированно: результат зависит ТОЛЬКО от содержимого data/*.csv,
даты среза (--date, по умолчанию сегодня) и config.json (stats.window_weeks).
Нет случайности и внешних вызовов.

Источники:
  data/vacancies.csv     — колонки: id, резюме, найдено, ..., статус, ...
  data/applications.csv  — колонки: вакансия_id, резюме, дата, ..., статус, ...

Метрики (за период):
  отклики            — строки applications.csv с `дата` в периоде
  приглашения        — отклики со статусом {приглашение, собеседование, оффер}
  отказы             — отклики со статусом {отказ}
  безответа          — отклики без ответа (статус вне {приглашение, собеседование, оффер, отказ})
  вакансий исследовано — строки vacancies.csv с `найдено` в периоде и статусом вне {не просмотрена, найдена, пусто}

Периоды: последние N недель (N = config.json → stats.window_weeks, по умолчанию 3;
ISO-неделя, пн-вс). Плюс разбивка по дням текущей недели.

Запуск:
  python3 scripts/stats.py [--date YYYY-MM-DD] [--out PATH]
"""
import argparse
import csv
import datetime as dt
import json
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # корень проекта
VACANCIES = os.path.join(BASE, "data", "vacancies.csv")
APPLICATIONS = os.path.join(BASE, "data", "applications.csv")
CONFIG = os.path.join(BASE, "config.json")


def load_window_weeks():
    """Окно статистики в неделях (config.json → stats.window_weeks, по умолчанию 3)."""
    try:
        with open(CONFIG, encoding="utf-8") as f:
            cfg = json.load(f)
        return max(1, int(cfg.get("stats", {}).get("window_weeks", 3)))
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return 3


WINDOW_WEEKS = load_window_weeks()

POSITIVE = {"приглашение", "собеседование", "оффер"}
REJECTED = {"отказ"}
NOT_INVESTIGATED = {"", "не просмотрена", "найдена"}

def week_label(i):
    """Подпись недели: 0=эта, 1=прошлая, 2=до этой (традиционные), дальше — по счёту."""
    if i == 0:
        return "эта неделя"
    if i == 1:
        return "прошлая"
    if i == 2:
        return "до этой"
    return f"{i} недель назад"


METRICS = ["отклики", "приглашения", "отказы", "исследовано", "безответа"]
LABELS = {
    "отклики": "Отклики",
    "приглашения": "Приглашения",
    "отказы": "Отказы",
    "исследовано": "Вакансий исследовано",
    "безответа": "Безответа",
}
WD = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]


def parse_date(s):
    s = (s or "").strip()
    if not s:
        return None
    try:
        return dt.date.fromisoformat(s)
    except ValueError:
        return None


def iso_week_start(d):
    """Понедельник ISO-недели, содержащей d."""
    return d - dt.timedelta(days=d.weekday())


def read_csv(path):
    if not os.path.exists(path):
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _norm_status(row, col):
    return (row.get(col) or "").strip().lower()


def compute(apps, vacs, ref):
    """Чистая детерминированная функция: данные + дата среза -> метрики."""
    ws = iso_week_start(ref)  # понедельник текущей недели

    def bucket(date):
        """0=эта неделя, 1=прошлая, ..., WINDOW_WEEKS-1=последняя в окне; иначе None."""
        if date is None:
            return None
        delta = (ws - iso_week_start(date)).days // 7
        return delta if 0 <= delta < WINDOW_WEEKS else None

    weeks = {i: {m: 0 for m in METRICS} for i in range(WINDOW_WEEKS)}

    for row in apps:
        b = bucket(parse_date(row.get("дата")))
        if b is None:
            continue
        st = _norm_status(row, "статус")
        weeks[b]["отклики"] += 1
        if st in POSITIVE:
            weeks[b]["приглашения"] += 1
        elif st in REJECTED:
            weeks[b]["отказы"] += 1
        else:
            weeks[b]["безответа"] += 1

    for row in vacs:
        b = bucket(parse_date(row.get("найдено")))
        if b is None:
            continue
        if _norm_status(row, "статус") not in NOT_INVESTIGATED:
            weeks[b]["исследовано"] += 1

    # по дням текущей недели
    days = {}
    for i in range(7):
        days[ws + dt.timedelta(days=i)] = {m: 0 for m in METRICS}
    for row in apps:
        d = parse_date(row.get("дата"))
        if d in days:
            st = _norm_status(row, "статус")
            days[d]["отклики"] += 1
            if st in POSITIVE:
                days[d]["приглашения"] += 1
            elif st in REJECTED:
                days[d]["отказы"] += 1
            else:
                days[d]["безответа"] += 1
    for row in vacs:
        d = parse_date(row.get("найдено"))
        if d in days and _norm_status(row, "статус") not in NOT_INVESTIGATED:
            days[d]["исследовано"] += 1

    return {"weeks": weeks, "days": days, "week_start": ws}


def bar(n, width=40):
    if n <= 0:
        return ""
    if n <= width:
        return "█" * n
    return "█" * width + f"…(+{n - width})"


def render(result, ref):
    ws = result["week_start"]
    weeks = result["weeks"]
    days = result["days"]
    end = ws + dt.timedelta(days=6)

    def wk_range(i):
        s = ws - dt.timedelta(weeks=i)
        e = s + dt.timedelta(days=6)
        return f"{s.day:02d}.{s.month:02d}–{e.day:02d}.{e.month:02d}"

    L = []
    L.append("# Статистика поиска работы\n")
    L.append("> ⚙️ Генерируется: `python3 scripts/stats.py` (детерминированно: данные + дата среза).")
    L.append("> Источники: `data/vacancies.csv`, `data/applications.csv`. **Не редактировать вручную.**")
    L.append(f"> Срез на: **{ref.isoformat()}** (неделя {ws.day:02d}.{ws.month:02d}–{end.day:02d}.{end.month:02d})\n")

    L.append("## Сводка по неделям\n")
    L.append("| Метрика | " + " | ".join(f"{week_label(i)}<br>({wk_range(i)})" for i in range(WINDOW_WEEKS)) + " |")
    L.append("|---|" + "---|" * WINDOW_WEEKS)
    for m in METRICS:
        L.append(f"| {LABELS[m]} | " + " | ".join(str(weeks[i][m]) for i in range(WINDOW_WEEKS)) + " |")
    L.append("")

    L.append("## Графики\n")
    for m in METRICS:
        L.append(f"### {LABELS[m]}\n")
        L.append("```")
        for i in range(WINDOW_WEEKS):
            n = weeks[i][m]
            L.append(f"{week_label(i):<12} | {n:>3} {bar(n)}")
        L.append("```\n")

    L.append(f"## По дням (эта неделя, {wk_range(0)})\n")
    L.append("| День | Отклики | Приглашения | Отказы | Исследовано | Безответа |")
    L.append("|---|---|---|---|---|---|")
    for i in range(7):
        d = ws + dt.timedelta(days=i)
        v = days[d]
        L.append(f"| {d.day:02d}.{d.month:02d} {WD[i]} | {v['отклики']} | {v['приглашения']} | {v['отказы']} | {v['исследовано']} | {v['безответа']} |")
    L.append("")

    L.append("## Как считаются метрики\n")
    L.append("- **Отклики** — строки `data/applications.csv` с `дата` в периоде.")
    L.append("- **Приглашения** — отклики со `статус` ∈ {приглашение, собеседование, оффер}.")
    L.append("- **Отказы** — отклики со `статус` = отказ.")
    L.append("- **Безответа** — отклики без ответа (`статус` ∉ {приглашение, собеседование, оффер, отказ}).")
    L.append("- **Вакансий исследовано** — строки `data/vacancies.csv` с `найдено` в периоде и `статус` ∉ {не просмотрена, найдена, пусто}.")
    L.append(f"- Неделя = ISO (пн–вс). Окно: {WINDOW_WEEKS} недель (config.json → stats.window_weeks); значения вне окна не учитываются.")
    L.append("")
    return "\n".join(L)


def to_json_summary(result, ref):
    """Компактная машиночитаемая сводка метрик (для --json)."""
    weeks = {str(i): result["weeks"][i] for i in sorted(result["weeks"])}
    days = {d.isoformat(): result["days"][d] for d in sorted(result["days"])}
    return {
        "window_weeks": WINDOW_WEEKS,
        "ref": ref.isoformat(),
        "week_start": result["week_start"].isoformat(),
        "weeks": weeks,
        "days": days,
        "total_apps": sum(w["отклики"] for w in result["weeks"].values()),
    }


def main():
    ap = argparse.ArgumentParser(description="Генерация data/stats.md из data/*.csv")
    ap.add_argument("--date", help="Дата среза YYYY-MM-DD (по умолчанию сегодня)")
    ap.add_argument("--out", default=os.path.join(BASE, "data", "stats.md"), help="Путь к выходному md")
    ap.add_argument("--json", action="store_true", help="Вывести компактный JSON-контракт {status,summary,errors} в stdout")
    args = ap.parse_args()

    try:
        ref = dt.date.fromisoformat(args.date) if args.date else dt.date.today()
        result = compute(read_csv(APPLICATIONS), read_csv(VACANCIES), ref)
        md = render(result, ref)
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(md)
    except Exception as e:
        if args.json:
            print(json.dumps({"status": "error", "summary": {}, "errors": [f"{type(e).__name__}: {e}"]}, ensure_ascii=False))
            sys.exit(1)
        raise

    if args.json:
        print(json.dumps({"status": "ok", "summary": to_json_summary(result, ref), "errors": []}, ensure_ascii=False))
    else:
        total_apps = sum(w["отклики"] for w in result["weeks"].values())
        print(f"OK: {args.out} (срез {ref.isoformat()}; откликов в окне {WINDOW_WEEKS} нед.: {total_apps})")


if __name__ == "__main__":
    main()
