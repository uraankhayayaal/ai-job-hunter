"""Генерация статистики поиска работы (data/stats.md).

Детерминированно: результат зависит ТОЛЬКО от данных (vacancies/applications),
даты среза и config.json (stats.window_weeks). Нет случайности и внешних вызовов.

Метрики (за период):
  отклики            — строки applications с `дата` в периоде
  приглашения        — отклики со статусом {приглашение, собеседование, оффер}
  отказы             — отклики со статусом {отказ}
  безответа          — отклики без ответа (статус вне {приглашение, собеседование, оффер, отказ})
  вакансий исследовано — строки vacancies с `найдено` в периоде и статусом вне {не просмотрена, найдена, пусто}

Периоды: последние N недель (N = config.json → stats.window_weeks, по умолчанию 3;
ISO-неделя, пн-вс). Плюс разбивка по дням текущей недели.

Ядро — compute/render/to_json_summary: чистые функции (данные + дата среза -> метрики).
CLI — main() (читает данные из Storage, пишет markdown).
Коды выхода: 0 = ок; 1 = ошибка.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys

from core.dates import parse_date
from core.workspace import Workspace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

POSITIVE = frozenset({"приглашение", "собеседование", "оффер"})
REJECTED = frozenset({"отказ"})
NOT_INVESTIGATED = frozenset({"", "не просмотрена", "найдена"})

METRICS = ["отклики", "приглашения", "отказы", "исследовано", "безответа"]
LABELS = {
    "отклики": "Отклики",
    "приглашения": "Приглашения",
    "отказы": "Отказы",
    "исследовано": "Вакансий исследовано",
    "безответа": "Безответа",
}
WD = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]


def week_label(i: int) -> str:
    """Подпись недели: 0=эта, 1=прошлая, 2=до этой (традиционные), дальше — по счёту."""
    if i == 0:
        return "эта неделя"
    if i == 1:
        return "прошлая"
    if i == 2:
        return "до этой"
    return f"{i} недель назад"


def iso_week_start(d: dt.date) -> dt.date:
    """Понедельник ISO-недели, содержащей d."""
    return d - dt.timedelta(days=d.weekday())


def _norm_status(row: dict, col: str) -> str:
    return (row.get(col) or "").strip().lower()


def load_window_weeks(config: dict) -> int:
    """Окно статистики в неделях (config → stats.window_weeks, по умолчанию 3)."""
    try:
        return max(1, int(config.get("stats", {}).get("window_weeks", 3)))
    except (ValueError, TypeError):
        return 3


def compute(apps: list[dict], vacs: list[dict], ref: dt.date, window_weeks: int) -> dict:
    """Чистая детерминированная функция: данные + дата среза -> метрики."""
    ws = iso_week_start(ref)  # понедельник текущей недели

    def bucket(date):
        """0=эта неделя, 1=прошлая, ..., window_weeks-1=последняя в окне; иначе None."""
        if date is None:
            return None
        delta = (ws - iso_week_start(date)).days // 7
        return delta if 0 <= delta < window_weeks else None

    weeks = {i: {m: 0 for m in METRICS} for i in range(window_weeks)}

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


def bar(n: int, width: int = 40) -> str:
    if n <= 0:
        return ""
    if n <= width:
        return "█" * n
    return "█" * width + f"…(+{n - width})"


def render(result: dict, ref: dt.date) -> str:
    ws = result["week_start"]
    weeks = result["weeks"]
    days = result["days"]
    window_weeks = len(weeks)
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
    L.append("| Метрика | " + " | ".join(f"{week_label(i)}<br>({wk_range(i)})" for i in range(window_weeks)) + " |")
    L.append("|---|" + "---|" * window_weeks)
    for m in METRICS:
        L.append(f"| {LABELS[m]} | " + " | ".join(str(weeks[i][m]) for i in range(window_weeks)) + " |")
    L.append("")

    L.append("## Графики\n")
    for m in METRICS:
        L.append(f"### {LABELS[m]}\n")
        L.append("```")
        for i in range(window_weeks):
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
    L.append(f"- Неделя = ISO (пн–вс). Окно: {window_weeks} недель (config.json → stats.window_weeks); значения вне окна не учитываются.")
    L.append("")
    return "\n".join(L)


def to_json_summary(result: dict, ref: dt.date) -> dict:
    """Компактная машиночитаемая сводка метрик (для --json)."""
    weeks = {str(i): result["weeks"][i] for i in sorted(result["weeks"])}
    days = {d.isoformat(): result["days"][d] for d in sorted(result["days"])}
    return {
        "window_weeks": len(result["weeks"]),
        "ref": ref.isoformat(),
        "week_start": result["week_start"].isoformat(),
        "weeks": weeks,
        "days": days,
        "total_apps": sum(w["отклики"] for w in result["weeks"].values()),
    }


_RU_TO_EN = {
    "отклики": "applications",
    "приглашения": "invitations",
    "отказы": "rejections",
    "исследовано": "investigated",
    "безответа": "no_response",
}


def _ru_to_en(m: dict) -> dict:
    """Метрики с русскими ключами -> английские (контракт API)."""
    return {en: int(m.get(ru, 0) or 0) for ru, en in _RU_TO_EN.items()}


def api_summary(result: dict, ref: dt.date) -> dict:
    """API-сводка с английскими ключами и списками (эндпоинт /dashboard/stats).

    Недели — список от текущей (index 0) к старым; дни — текущая неделя (пн–вс).
    """
    ws = result["week_start"]
    weeks = []
    for i in sorted(result["weeks"]):
        start = ws - dt.timedelta(weeks=i)
        weeks.append({
            "index": i,
            "label": week_label(i),
            "start": start.isoformat(),
            "end": (start + dt.timedelta(days=6)).isoformat(),
            **_ru_to_en(result["weeks"][i]),
        })
    days = []
    for d in sorted(result["days"]):
        days.append({
            "date": d.isoformat(),
            "weekday": WD[d.weekday()],
            **_ru_to_en(result["days"][d]),
        })
    return {
        "window_weeks": len(result["weeks"]),
        "ref": ref.isoformat(),
        "week_start": ws.isoformat(),
        "weeks": weeks,
        "days": days,
        "total_applications": sum(w["applications"] for w in weeks),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Генерация data/stats.md из данных")
    ap.add_argument("--date", help="Дата среза YYYY-MM-DD (по умолчанию сегодня)")
    ap.add_argument("--out", default="", help="Путь к выходному md (по умолчанию <data-dir>/stats.md)")
    ap.add_argument("--data-dir", default=None, help="Каталог данных (по умолчанию <root>/data)")
    ap.add_argument("--json", action="store_true",
                    help="Вывести компактный JSON-контракт {status,summary,errors} в stdout")
    args = ap.parse_args(argv)

    ws = Workspace(user_id=1, data_dir=args.data_dir)
    try:
        window_weeks = load_window_weeks(ws.config)
        ref = parse_date(args.date) if args.date else dt.date.today()
        if ref is None:
            raise ValueError(f"неверная дата: {args.date}")
        storage = ws.storage
        result = compute(storage.load_applications(), storage.load_vacancies(),
                         ref, window_weeks)
        md = render(result, ref)
        out = os.path.abspath(args.out) if args.out else str(ws.data_dir_path / "stats.md")
        os.makedirs(os.path.dirname(out), exist_ok=True)
        with open(out, "w", encoding="utf-8") as f:
            f.write(md)
    except Exception as e:
        if args.json:
            print(json.dumps({"status": "error", "summary": {},
                              "errors": [f"{type(e).__name__}: {e}"]}, ensure_ascii=False))
            return 1
        raise
    finally:
        ws.close()

    if args.json:
        print(json.dumps({"status": "ok", "summary": to_json_summary(result, ref),
                          "errors": []}, ensure_ascii=False))
    else:
        total_apps = sum(w["отклики"] for w in result["weeks"].values())
        print(f"OK: {out} (срез {ref.isoformat()}; "
              f"откликов в окне {window_weeks} нед.: {total_apps})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
