#!/usr/bin/env python3
"""Детерминированные тесты core/sync_negotiations.py (без сети).

Создаёт временный data-dir с фикстурами (applications.csv, vacancies.csv)
и JSON-файлы negotiations, проверяет:
  - маппинг статусов ленты -> applications.csv / vacancies.csv;
  - переходы только вперёд (без отката), терминальные состояния не меняются;
  - обновляется только последняя строка отклика (повторный отклик);
  - unmatched (вакансия в ленте без строки отклика);
  - чаты: needs_attention + matched_vacancy_id;
  - идемпотентность (повторный прогон без изменений);
  - dry-run не пишет файлы.
"""
import json
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core import status  # noqa: E402
from core import sync_negotiations as sn  # noqa: E402
from core.workspace import Workspace  # noqa: E402


def check(cond, msg):
    if not cond:
        print("FAIL: %s" % msg)
        sys.exit(1)
    print("ok: %s" % msg)


def app_row(vid, resume, date, company, title, status):
    return {"вакансия_id": vid, "резюме": resume, "дата": date,
            "компания": company, "вакансия": title,
            "гипотеза": "", "кастомизация": "", "статус": status, "примечания": ""}


def vac_row(vid, resume, company, title, status):
    return {"id": vid, "резюме": resume, "найдено": "2026-11-01",
            "исследовано": "2026-11-02", "компания": company, "вакансия": title,
            "url": "https://hh.ru/vacancy/%s" % vid, "вилка": "", "формат": "удалённо",
            "релевантность": "высокая", "важное": "", "треб_общие": "",
            "треб_ключевые": "", "треб_нишевые": "", "статус": status,
            "топ10": "", "отклик": "", "повтор_не_ранее": "", "примечания": ""}


def setup():
    data_dir = tempfile.mkdtemp(prefix="sync_data_")
    ws = Workspace(user_id=1, data_dir=data_dir)
    apps = [
        app_row("1001", "R1", "2026-12-01", "Ozon Tech", "Senior Go Developer", "отправлен"),
        app_row("1001", "R1", "2026-12-10", "Ozon Tech", "Senior Go Developer", "отправлен"),  # повтор
        app_row("1002", "R1", "2026-12-05", "Сбер. IT", "AI Engineer LLM", "просмотрен"),
        app_row("1003", "R2", "2026-11-20", "Яндекс", "PHP Developer", "отказ"),
        app_row("1004", "R1", "2026-11-01", "VK", "ML Platform Go", "собеседование"),
        app_row("1005", "R1", "2026-11-10", "Альфа-Банк", "Go Developer", "собеседование"),
    ]
    ws.storage.save_applications(apps)
    vacs = [
        vac_row("1001", "R1", "Ozon Tech", "Senior Go Developer", "отклик"),
        vac_row("1002", "R1", "Сбер. IT", "AI Engineer LLM", "рассматриваю"),
        vac_row("1003", "R2", "Яндекс", "PHP Developer", "отказ"),
        vac_row("1004", "R1", "VK", "ML Platform Go", "собеседование"),
        vac_row("1005", "R1", "Альфа-Банк", "Go Developer", "ответ"),
    ]
    ws.storage.save_vacancies(vacs)
    return ws


def neg_file(path, items, chats=None):
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"url": "https://hh.ru/applicant/negotiations", "page": "1",
                   "total": str(len(items)), "tabs": {}, "count": len(items),
                   "pages": ["1"], "items": items, "chats": chats or []},
                  f, ensure_ascii=False)


def item(vid, title, company, status):
    return {"id": vid, "title": title, "company": company,
            "status": status, "date": "вчера"}


def main():
    ws = setup()
    scratch = tempfile.mkdtemp(prefix="sync_scratch_")

    # --- advance(): чистая логика переходов
    check(status.advance_status("отправлен", "просмотрен",
                                status.APPLICATION_STATUS_RANK,
                                status.TERMINAL_APPLICATION_STATUSES) == "просмотрен",
          "advance: отправлен -> просмотрен")
    check(status.advance_status("просмотрен", "отправлен",
                                status.APPLICATION_STATUS_RANK,
                                status.TERMINAL_APPLICATION_STATUSES) is None,
          "advance: без отката (просмотрен <- отправлен)")
    check(status.advance_status("отказ", "просмотрен",
                                status.APPLICATION_STATUS_RANK,
                                status.TERMINAL_APPLICATION_STATUSES) is None,
          "advance: терминальный отказ не меняется")
    check(status.advance_status("собеседование", "отказ",
                                status.APPLICATION_STATUS_RANK,
                                status.TERMINAL_APPLICATION_STATUSES) == "отказ",
          "advance: собеседование -> отказ")
    check(status.advance_status("", "просмотрен",
                                status.APPLICATION_STATUS_RANK,
                                status.TERMINAL_APPLICATION_STATUSES) == "просмотрен",
          "advance: пустой статус -> значение ленты")
    check(status.advance_status("собеседование", "собеседование",
                                status.APPLICATION_STATUS_RANK,
                                status.TERMINAL_APPLICATION_STATUSES) is None,
          "advance: тот же ранг -> без изменений")
    check(status.advance_status("рассматриваю", "ответ",
                                status.VACANCY_STATUS_RANK,
                                status.TERMINAL_VACANCY_STATUSES) == "ответ",
          "advance(vac): рассматриваю -> ответ")
    check(status.advance_status("отклик", "отклик",
                                status.VACANCY_STATUS_RANK,
                                status.TERMINAL_VACANCY_STATUSES) is None,
          "advance(vac): тот же ранг -> без изменений")

    # --- основной прогон
    f1 = os.path.join(scratch, "neg_p1.json")
    neg_file(f1, [
        item("1001", "Senior Go Developer", "Ozon Tech", "Просмотрен"),
        item("1002", "AI Engineer LLM", "Сбер. IT", "Приглашение"),
        item("1003", "PHP Developer", "Яндекс", "Просмотрен"),       # отказ (терминальный)
        item("1004", "ML Platform Go", "VK", "Собеседование"),       # уже собеседование
        item("1005", "Go Developer", "Альфа-Банк", "Отказ"),
        item("1006", "Unknown Vacancy", "Рандом", "Не просмотрен"),  # нет в applications.csv
    ], chats=[
        {"chat_id": "c1", "title": "Senior Go Developer", "company": "Ozon Tech",
         "time": "08:00", "last_message": "Добрый день! Приглашаем на интервью"},
        {"chat_id": "c2", "title": "AI Engineer LLM", "company": "Сбер. IT",
         "time": "вчера", "last_message": "Отклик на вакансию"},
        {"chat_id": "c3", "title": "Go Developer", "company": "Альфа-Банк",
         "time": "вчера", "last_message": "Отказ: не подошли"},
    ])
    f2 = os.path.join(scratch, "neg_p2.json")
    neg_file(f2, [
        item("1007", "Page Two Item", "Другая Компания", "Просмотрен"),  # дедуп/merge
    ])

    res = sn.sync([f1, f2], ws.storage)
    check(res["status"] == "ok", "sync: status ok")
    check(res["items_total"] == 7, "sync: items_total 7 (6 + 1 со второй страницы)")

    apps = ws.storage.load_applications()
    by_id = {}
    for r in apps:
        by_id.setdefault(r["вакансия_id"], []).append(r)

    # 1001: две строки — обновляется только последняя (2026-12-10)
    rows1001 = sorted(by_id["1001"], key=lambda r: r["дата"])
    check(rows1001[0]["статус"] == "отправлен", "1001: старая строка (повтор) не тронута")
    check(rows1001[1]["статус"] == "просмотрен", "1001: последняя строка -> просмотрен")
    check("hh: Просмотрен" in rows1001[1]["примечания"], "1001: примечание с датой hh")

    # 1002: просмотрен -> приглашение; vac: рассматриваю -> ответ
    check(by_id["1002"][0]["статус"] == "приглашение", "1002: -> приглашение")
    v1002 = ws.storage.find_vacancy("1002", "R1")
    check(v1002["статус"] == "ответ", "1002 vac: рассматриваю -> ответ")

    # 1003: отказ — терминальный, не меняется
    check(by_id["1003"][0]["статус"] == "отказ", "1003: терминальный отказ не меняется")
    v1003 = ws.storage.find_vacancy("1003", "R2")
    check(v1003["статус"] == "отказ", "1003 vac: отказ не меняется")

    # 1004: уже собеседование — без изменений
    check(by_id["1004"][0]["статус"] == "собеседование", "1004: без изменений (тот же статус)")

    # 1005: собеседование -> отказ; vac: ответ -> отказ
    check(by_id["1005"][0]["статус"] == "отказ", "1005: -> отказ")
    v1005 = ws.storage.find_vacancy("1005", "R1")
    check(v1005["статус"] == "отказ", "1005 vac: ответ -> отказ")

    # unmatched
    check(len(res["unmatched"]) == 2, "unmatched: 2 (1006, 1007 — нет строк откликов)")
    um_ids = sorted(u["id"] for u in res["unmatched"])
    check(um_ids == ["1006", "1007"], "unmatched: id 1006 и 1007")

    # чаты
    chats = {c["chat_id"]: c for c in res["chats"]}
    check(chats["c1"]["needs_attention"] is True, "chat c1: needs_attention (реальное сообщение)")
    check(chats["c1"]["matched_vacancy_id"] == "1001", "chat c1: matched_vacancy_id 1001")
    check(chats["c2"]["needs_attention"] is False, "chat c2: «Отклик на вакансию» — без внимания")
    check(chats["c3"]["needs_attention"] is True, "chat c3: отказ в чате — needs_attention")

    # --- идемпотентность
    res2 = sn.sync([f1, f2], ws.storage)
    check(res2["applications_updated"] == [], "повторный прогон: applications без изменений")
    check(res2["vacancies_updated"] == [], "повторный прогон: vacancies без изменений")

    # --- dry-run не пишет
    app_path = os.path.join(ws.data_dir_path, "applications.csv")
    before = open(app_path, encoding="utf-8").read()
    f3 = os.path.join(scratch, "neg_p3.json")
    neg_file(f3, [item("1004", "ML Platform Go", "VK", "Выход на работу")])
    res3 = sn.sync([f3], ws.storage, dry_run=True)
    after = open(app_path, encoding="utf-8").read()
    check(before == after, "dry-run: файл не изменён")
    check(len(res3["applications_updated"]) == 1, "dry-run: изменения посчитаны")
    check(res3["applications_updated"][0]["new"] == "оффер", "dry-run: собеседование -> оффер")
    check(all(r["статус"] != "оффер" for r in ws.storage.load_applications()
              if r["вакансия_id"] == "1004"),
          "dry-run: CSV реально не записан")

    print("PASS: все проверки sync_negotiations")


if __name__ == "__main__":
    main()
