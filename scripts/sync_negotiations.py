#!/usr/bin/env python3
"""Синхронизация статусов откликов по hh.ru negotiations (extract_negotiations.js).

Использование:
  python3 scripts/sync_negotiations.py --files .scratch/vac/negotiations_p1.json \
      .scratch/vac/negotiations_p2.json [--data-dir data] [--dry-run] [--json]

Вход: один или несколько JSON-файлов из extract_negotiations.js
  ({url, page, total, tabs, items: [{id, title, company, status, date}], chats: [...]}).

Обработка:
  - items всех страниц мержатся по id (первый файл приоритетнее);
  - applications.csv: для ПОСЛЕДНЕЙ строки отклика (по дате) на вакансию из ленты
    обновляется статус (только вперёд по рангу; терминальные оффер/отказ не меняются)
    и дописывается примечание «hh: {статус ленты} ({дата})»;
  - vacancies.csv: строка (id, резюме) — резюме берётся из последней строки отклика —
    обновляется статус (только вперёд по потоку вакансий);
  - чаты — только отчёт (без записи в CSV): сообщения требуют решения
    оркестратора/пользователя (quick-reply — правила в скилле hh-apply).

Ранги статусов и переходы «только вперёд» — в storage.py (единый источник).

Выход (--json): {status, files, items_total, applications_updated, vacancies_updated,
                 unmatched, chats}.
Exit code: 0 = ок.
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import storage

# Статус ленты hh.ru -> applications.csv
APP_MAP = {
    "Не просмотрен": "отправлен",
    "Просмотрен": "просмотрен",
    "Приглашение": "приглашение",
    "Собеседование": "собеседование",
    "Отказ": "отказ",
    "Выход на работу": "оффер",
}

# Статус ленты hh.ru -> vacancies.csv
VAC_MAP = {
    "Не просмотрен": "отклик",
    "Просмотрен": "отклик",
    "Приглашение": "ответ",
    "Собеседование": "собеседование",
    "Отказ": "отказ",
    "Выход на работу": "оффер",
}

# Ранги/терминалы/переходы — единый источник в storage.py (алиасы для совместимости)
APP_RANK = storage.APPLICATION_STATUS_RANK
APP_TERMINAL = storage.TERMINAL_APPLICATION_STATUSES
VAC_RANK = storage.VACANCY_STATUS_RANK
VAC_TERMINAL = storage.TERMINAL_VACANCY_STATUSES
advance = storage.advance_status


def norm_title(s):
    return re.sub(r"\s+", " ", (s or "").lower()).strip()


def load_negotiations(files):
    """Мерж items по id (первый файл приоритетнее) + дедуп чатов по chat_id."""
    items = {}
    chats = []
    seen_chats = set()
    for fp in files:
        with open(fp, encoding="utf-8") as f:
            d = json.load(f)
        for it in d.get("items", []):
            vid = str(it.get("id") or "").strip()
            if vid and vid not in items:
                items[vid] = it
        for c in d.get("chats", []):
            cid = str(c.get("chat_id") or "").strip()
            if cid and cid not in seen_chats:
                seen_chats.add(cid)
                chats.append(c)
    return items, chats


def latest_app_index(apps, vid):
    """Индекс последней строки отклика (по дате) на вакансию или None."""
    best_i, best_d = None, None
    for i, r in enumerate(apps):
        if (r.get("вакансия_id") or "").strip() != vid:
            continue
        d = storage.parse_date(r.get("дата"))
        if best_i is None or (d is not None and (best_d is None or d >= best_d)):
            best_i, best_d = i, d
    return best_i


def append_note(row, col, note):
    prev = (row.get(col) or "").strip()
    row[col] = (prev + "; " + note) if prev else note


def sync(files, data_dir=storage.DATA_DIR, dry_run=False):
    """Ядро синхронизации. Возвращает результат (dict)."""
    items, chats = load_negotiations(files)
    apps = storage.load_applications(data_dir)
    vacs = storage.load_vacancies(data_dir)
    today = storage.today_str()

    vac_by_key = {}
    for i, r in enumerate(vacs):
        vac_by_key.setdefault(
            ((r.get("id") or "").strip(), (r.get("резюме") or "").strip()), i)

    app_updated, vac_updated, unmatched = [], [], []
    for vid, it in items.items():
        hh_status = (it.get("status") or "").strip()
        app_new = APP_MAP.get(hh_status)
        if not hh_status or app_new is None:
            continue
        ai = latest_app_index(apps, vid)
        if ai is None:
            unmatched.append({
                "id": vid,
                "title": it.get("title") or "",
                "company": it.get("company") or "",
                "hh_status": hh_status,
                "reason": "нет строки в applications.csv",
            })
            continue
        r = apps[ai]
        resume = (r.get("резюме") or "").strip()
        old = (r.get("статус") or "").strip()
        new = advance(old, app_new, APP_RANK, APP_TERMINAL)
        if new and new != old:
            r["статус"] = new
            append_note(r, "примечания", "hh: %s (%s)" % (hh_status, today))
            app_updated.append({
                "вакансия_id": vid, "резюме": resume,
                "old": old, "new": new, "hh_status": hh_status,
            })
        vi = vac_by_key.get((vid, resume))
        if vi is not None:
            vr = vacs[vi]
            vold = (vr.get("статус") or "").strip()
            vnew = advance(vold, VAC_MAP.get(hh_status), VAC_RANK, VAC_TERMINAL)
            if vnew and vnew != vold:
                vr["статус"] = vnew
                append_note(vr, "примечания", "hh: %s (%s)" % (hh_status, today))
                vac_updated.append({
                    "id": vid, "резюме": resume,
                    "old": vold, "new": vnew, "hh_status": hh_status,
                })

    if not dry_run:
        if app_updated:
            storage.save_applications(apps, data_dir)
        if vac_updated:
            storage.save_vacancies(vacs, data_dir)

    # Чаты: отчёт + best-effort сопоставление по заголовку вакансии
    app_titles = {}
    for r in apps:
        t = norm_title(r.get("вакансия"))
        if t:
            app_titles.setdefault(t, []).append((r.get("вакансия_id") or "").strip())
    for c in chats:
        lm = (c.get("last_message") or "").strip()
        c["needs_attention"] = bool(lm) and lm != "Отклик на вакансию"
        t = norm_title(c.get("title"))
        matches = app_titles.get(t, [])
        c["matched_vacancy_id"] = matches[0] if matches else None

    return {
        "status": "ok",
        "files": files,
        "items_total": len(items),
        "applications_updated": app_updated,
        "vacancies_updated": vac_updated,
        "unmatched": unmatched,
        "chats": chats,
    }


def print_report(result):
    print("items: %d | applications: %d | vacancies: %d | unmatched: %d | chats: %d"
          % (result["items_total"], len(result["applications_updated"]),
             len(result["vacancies_updated"]), len(result["unmatched"]),
             len(result["chats"])))
    for u in result["applications_updated"]:
        print("app  %s %s: %s -> %s (hh: %s)" % (
            u["вакансия_id"], u["резюме"], u["old"], u["new"], u["hh_status"]))
    for u in result["vacancies_updated"]:
        print("vac  %s %s: %s -> %s (hh: %s)" % (
            u["id"], u["резюме"], u["old"], u["new"], u["hh_status"]))
    for u in result["unmatched"]:
        print("??   %s %s [%s] (hh: %s)" % (
            u["id"], u["company"], u["title"][:50], u["hh_status"]))
    for c in result["chats"]:
        if c.get("needs_attention"):
            print("chat %s %s | %s | %s" % (
                c.get("chat_id"), c.get("company"),
                (c.get("title") or "")[:50], (c.get("last_message") or "")[:60]))


def main():
    ap = argparse.ArgumentParser(
        description="Синхронизация статусов откликов по negotiations hh.ru")
    ap.add_argument("--files", nargs="+", required=True,
                    help="JSON-файлы из extract_negotiations.js")
    ap.add_argument("--data-dir", default=storage.DATA_DIR)
    ap.add_argument("--dry-run", action="store_true",
                    help="не писать CSV, только отчёт")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    result = sync(args.files, args.data_dir, args.dry_run)
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print_report(result)
    sys.exit(0)


if __name__ == "__main__":
    main()
