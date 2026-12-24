"""Синхронизация статусов откликов по hh.ru negotiations (extract_negotiations.js).

Вход: один или несколько JSON-файлов из extract_negotiations.js
  ({url, page, total, tabs, items: [{id, title, company, status, date}], chats: [...]}).

Обработка:
  - items всех страниц мержатся по id (первый файл приоритетнее);
  - applications: для ПОСЛЕДНЕЙ строки отклика (по дате) на вакансию из ленты
    обновляется статус (только вперёд по рангу; терминальные оффер/отказ не меняются)
    и дописывается примечание «hh: {статус ленты} ({дата})»;
  - vacancies: строка (id, резюме) — резюме берётся из последней строки отклика —
    обновляется статус (только вперёд по потоку вакансий);
  - чаты — только отчёт (без записи в CSV): сообщения требуют решения
    оркестратора/пользователя (quick-reply — правила в скилле hh-apply).

Ядро — sync(files, storage, dry_run): принимает Storage ABC, не вызывает sys.exit.
CLI — main(). Exit code: 0 = ок.
"""
from __future__ import annotations

import argparse
import json
import re
import sys

from core.dates import parse_date, today_str
from core.status import (
    APPLICATION_STATUS_RANK,
    TERMINAL_APPLICATION_STATUSES,
    TERMINAL_VACANCY_STATUSES,
    VACANCY_STATUS_RANK,
    advance_status,
)
from core.storage.base import Storage
from core.workspace import Workspace

# Статус ленты hh.ru -> applications
APP_MAP: dict[str, str] = {
    "Не просмотрен": "отправлен",
    "Просмотрен": "просмотрен",
    "Приглашение": "приглашение",
    "Собеседование": "собеседование",
    "Отказ": "отказ",
    "Выход на работу": "оффер",
}

# Статус ленты hh.ru -> vacancies
VAC_MAP: dict[str, str] = {
    "Не просмотрен": "отклик",
    "Просмотрен": "отклик",
    "Приглашение": "ответ",
    "Собеседование": "собеседование",
    "Отказ": "отказ",
    "Выход на работу": "оффер",
}


def norm_title(s: str | None) -> str:
    return re.sub(r"\s+", " ", (s or "").lower()).strip()


def load_negotiations(files: list[str]) -> tuple[dict[str, dict], list[dict]]:
    """Мерж items по id (первый файл приоритетнее) + дедуп чатов по chat_id."""
    items: dict[str, dict] = {}
    chats: list[dict] = []
    seen_chats: set[str] = set()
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


def latest_app_index(apps: list[dict], vid: str) -> int | None:
    """Индекс последней строки отклика (по дате) на вакансию или None."""
    best_i: int | None = None
    best_d = None
    for i, r in enumerate(apps):
        if (r.get("вакансия_id") or "").strip() != vid:
            continue
        d = parse_date(r.get("дата"))
        if best_i is None or (d is not None and (best_d is None or d >= best_d)):
            best_i, best_d = i, d
    return best_i


def append_note(row: dict, col: str, note: str) -> None:
    prev = (row.get(col) or "").strip()
    row[col] = (prev + "; " + note) if prev else note


def sync(files: list[str], storage: Storage, dry_run: bool = False) -> dict:
    """Ядро синхронизации. Возвращает результат (dict), не вызывает sys.exit."""
    items, chats = load_negotiations(files)
    apps = storage.load_applications()
    vacs = storage.load_vacancies()
    today = today_str()

    vac_by_key: dict[tuple[str, str], int] = {}
    for i, r in enumerate(vacs):
        vac_by_key.setdefault(
            ((r.get("id") or "").strip(), (r.get("резюме") or "").strip()), i)

    app_updated: list[dict] = []
    vac_updated: list[dict] = []
    unmatched: list[dict] = []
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
                "reason": "нет строки в applications",
            })
            continue
        r = apps[ai]
        resume = (r.get("резюме") or "").strip()
        old = (r.get("статус") or "").strip()
        new = advance_status(old, app_new,
                             APPLICATION_STATUS_RANK,
                             TERMINAL_APPLICATION_STATUSES)
        if new and new != old:
            r["статус"] = new
            append_note(r, "примечания", f"hh: {hh_status} ({today})")
            app_updated.append({
                "вакансия_id": vid, "резюме": resume,
                "old": old, "new": new, "hh_status": hh_status,
            })
        vi = vac_by_key.get((vid, resume))
        if vi is not None:
            vr = vacs[vi]
            vold = (vr.get("статус") or "").strip()
            vnew = advance_status(vold, VAC_MAP.get(hh_status),
                                  VACANCY_STATUS_RANK,
                                  TERMINAL_VACANCY_STATUSES)
            if vnew and vnew != vold:
                vr["статус"] = vnew
                append_note(vr, "примечания", f"hh: {hh_status} ({today})")
                vac_updated.append({
                    "id": vid, "резюме": resume,
                    "old": vold, "new": vnew, "hh_status": hh_status,
                })

    if not dry_run:
        if app_updated:
            storage.save_applications(apps)
        if vac_updated:
            storage.save_vacancies(vacs)

    # Чаты: отчёт + best-effort сопоставление по заголовку вакансии
    app_titles: dict[str, list[str]] = {}
    for r in apps:
        t = norm_title(r.get("вакансия"))
        if t:
            app_titles.setdefault(t, []).append(
                (r.get("вакансия_id") or "").strip())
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


def print_report(result: dict) -> None:
    print(f"items: {result['items_total']} | applications: "
          f"{len(result['applications_updated'])} | vacancies: "
          f"{len(result['vacancies_updated'])} | unmatched: "
          f"{len(result['unmatched'])} | chats: {len(result['chats'])}")
    for u in result["applications_updated"]:
        print(f"app  {u['вакансия_id']} {u['резюме']}: "
              f"{u['old']} -> {u['new']} (hh: {u['hh_status']})")
    for u in result["vacancies_updated"]:
        print(f"vac  {u['id']} {u['резюме']}: "
              f"{u['old']} -> {u['new']} (hh: {u['hh_status']})")
    for u in result["unmatched"]:
        print(f"??   {u['id']} {u['company']} {str(u['title'])[:50]} "
              f"(hh: {u['hh_status']})")
    for c in result["chats"]:
        if c.get("needs_attention"):
            print(f"chat {c.get('chat_id')} {c.get('company')} | "
                  f"{str(c.get('title') or '')[:50]} | "
                  f"{str(c.get('last_message') or '')[:60]}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Синхронизация статусов откликов по negotiations hh.ru")
    ap.add_argument("--files", nargs="+", required=True,
                    help="JSON-файлы из extract_negotiations.js")
    ap.add_argument("--data-dir", default=None,
                    help="Каталог данных (по умолчанию <root>/data)")
    ap.add_argument("--dry-run", action="store_true",
                    help="не писать в БД, только отчёт")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    ws = Workspace(user_id=1, data_dir=args.data_dir)
    try:
        result = sync(args.files, ws.storage, args.dry_run)
        if args.json:
            print(json.dumps(result, ensure_ascii=False))
        else:
            print_report(result)
        return 0
    finally:
        ws.close()


if __name__ == "__main__":
    sys.exit(main())
