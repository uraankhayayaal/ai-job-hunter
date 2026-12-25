"""Применение результатов триажа и классификации к данным (шаг 2).

Две фазы:
  pool (всегда): строки vacancies для всех новых ID из triage_{resume}.json —
    исключённые компании → статус «отсеяна_авто» + примечание, остальные →
    «не просмотрена»; ID исключённых компаний помечаются в state processed
    (чтобы их не собирали повторно). Существующие строки не деградируют:
    заполняются только пустые поля, статус меняется только из «не просмотрена».
  research (--classified PATH): события vacancies_research (append) + обновление
    vacancies (исследовано, вилка, формат, релевантность, 3 слоя, статус,
    fit_score) по классификации LLM, присоединённой к details_{resume}_*.json
    по id — вилка/формат/компания берутся детерминированно из деталей, не из
    вывода LLM. Статус не откатывается, если вакансия уже в конвейере откликов.

Файл классификации — JSON-массив объектов (только интеллектуальные поля):
  {id, req_common, req_key, req_niche, relevance, important, fit_score}
  (fit_score — число 1..10; топ10 классификатором НЕ пишется — его
  детерминированно ставит pick_top10)

Ядро — pool_phase/research_phase: принимают Storage. CLI — main().
Коды выхода: 0 = ок; 1 = ошибка.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sys

from core.models import DEFAULT_SOURCE
from core.roles import list_slots
from core.storage.base import Storage
from core.workspace import Workspace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SEARCH_DIR = os.path.join(ROOT, ".scratch", "vac")
ADVANCED_STATUSES = frozenset({"отклик", "ответ", "собеседование", "оффер", "отказ", "закрыта"})


def derive_format(d: dict) -> str:
    """Формат работы из деталей: удалённо/гибрид/офис + город."""
    cond = (d.get("cond") or "").lower()
    loc = (d.get("loc") or "").split("\n")[0].strip()
    city = loc.split(",")[0].strip() if loc else ""
    has_remote = bool(d.get("remote")) or "удал" in cond
    has_hybrid = "гибрид" in cond
    if has_remote and has_hybrid:
        base = "гибрид/удалённо"
    elif has_remote:
        base = "удалённо"
    elif has_hybrid:
        base = "гибрид"
    else:
        base = "офис"
    return f"{base} ({city})" if city else base


def derive_salary(d: dict) -> str:
    s = (d.get("salary") or "").strip()
    if not s or "не указан" in s.lower():
        return "не указана"
    return s


def parse_fit_score(val: object) -> int | None:
    """Числовой fit_score из классификатора (1..10) или None."""
    try:
        n = int(str(val).strip())
    except (TypeError, ValueError):
        return None
    return n if 1 <= n <= 10 else None


def load_details(search_dir: str, resume: str) -> dict[str, dict]:
    """Все details_{resume}_*.json → {id: detail} (новые файлы перекрывают старые)."""
    pat = re.compile(rf"^details_{resume.lower()}_\d{{8}}_\d{{6}}_\d+\.json$")
    files: list[str] = []
    if os.path.isdir(search_dir):
        for name in sorted(os.listdir(search_dir)):
            if pat.match(name):
                files.append(os.path.join(search_dir, name))
    by_id: dict[str, dict] = {}
    for path in files:
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            continue
        for d in data:
            vid = str(d.get("id", "")).strip()
            if vid:
                by_id[vid] = d
    return by_id


def pool_phase(
    triage: dict,
    resume: str,
    storage: Storage,
    source_name: str = DEFAULT_SOURCE,
) -> tuple[int, int, int]:
    """Строки пула в vacancies для всех новых ID триажа.

    source/url берутся из элементов триажа (мульти-сурсность); при отсутствии —
    дефолтный источник и URL hh.ru.
    """
    today = datetime.date.today().isoformat()
    created = updated = excluded_marked = 0
    marked: list[str] = []
    for it in triage.get("excluded", []) + triage.get("candidates", []):
        vid = str(it.get("id", "")).strip()
        if not vid:
            continue
        src = (it.get("source") or "").strip() or source_name
        url = (it.get("url") or "").strip() or f"https://hh.ru/vacancy/{vid}"
        is_excl = it.get("reason") == "excluded_company"
        excl_name = it.get("excluded_company", "")
        row = storage.find_vacancy(vid, resume, src)
        if row is None:
            rec = {"id": vid, "резюме": resume, "найдено": today,
                   "компания": it.get("company", ""),
                   "вакансия": it.get("title", ""), "url": url,
                   "source": src}
            if is_excl:
                rec["статус"] = "отсеяна_авто"
                rec["примечания"] = f"Исключённая компания: {excl_name}"
                marked.append(vid)
            else:
                rec["статус"] = "не просмотрена"
            storage.upsert_vacancy(rec)
            created += 1
            continue
        patch = {"id": vid, "резюме": resume, "source": src}
        changed = False
        for col, val in (("компания", it.get("company")),
                         ("вакансия", it.get("title")),
                         ("url", url), ("найдено", today)):
            if val and not (row.get(col) or "").strip():
                patch[col] = val
                changed = True
        if is_excl and (row.get("статус") or "") in ("", "не просмотрена"):
            patch["статус"] = "отсеяна_авто"
            patch["примечания"] = f"Исключённая компания: {excl_name}"
            marked.append(vid)
            changed = True
        if changed:
            storage.upsert_vacancy(patch)
            updated += 1
    if marked:
        storage.mark_processed(resume, marked)
    excluded_marked = len(marked)
    return created, updated, excluded_marked


def research_phase(
    classified: list[dict],
    details_by_id: dict[str, dict],
    triage_by_id: dict[str, dict],
    resume: str,
    storage: Storage,
    source_name: str = DEFAULT_SOURCE,
) -> int:
    """События исследования в research + обновление vacancies.

    source/url берутся из деталей/триажа (мульти-сурсность); при отсутствии —
    дефолтный источник и URL hh.ru.
    """
    today = datetime.date.today().isoformat()
    n = 0
    for c in classified:
        vid = str(c.get("id", "")).strip()
        if not vid:
            continue
        d = details_by_id.get(vid, {})
        t = triage_by_id.get(vid, {})
        company = (d.get("company") or t.get("company") or "").strip()
        title = (d.get("title") or t.get("title") or "").strip()
        src = (d.get("source") or t.get("source") or "").strip() or source_name
        url = (d.get("url") or t.get("url") or "").strip() \
            or f"https://hh.ru/vacancy/{vid}"
        salary = derive_salary(d) if d else "не указана"
        fmt = derive_format(d) if d else ""
        relevance = (c.get("relevance") or "").strip()

        row = storage.find_vacancy(vid, resume, src)
        if row:
            old_salary = (row.get("вилка") or "").strip()
            if salary == "не указана" and old_salary:
                salary = old_salary
            old_fmt = (row.get("формат") or "").strip()
            if not fmt and old_fmt:
                fmt = old_fmt

        new_status = "рассматриваю" if relevance.startswith(("высокая", "средняя")) \
            else "проанализирована"
        if row and (row.get("статус") or "") in ADVANCED_STATUSES:
            new_status = row["статус"]

        rec = {
            "id": vid, "резюме": resume, "исследовано": today,
            "компания": company, "вакансия": title,
            "url": url, "source": src,
            "вилка": salary, "формат": fmt, "релевантность": relevance,
            "важное": (c.get("important") or "").strip(),
            "треб_общие": (c.get("req_common") or "").strip(),
            "треб_ключевые": (c.get("req_key") or "").strip(),
            "треб_нишевые": (c.get("req_niche") or "").strip(),
            "статус": new_status,
        }
        fs = parse_fit_score(c.get("fit_score"))
        if fs is not None:
            rec["fit_score"] = str(fs)
        storage.upsert_vacancy(rec)
        storage.append_research_event({
            "дата": today, "id": vid, "резюме": resume,
            "компания": company, "вакансия": title,
            "треб_общие": rec["треб_общие"],
            "треб_ключевые": rec["треб_ключевые"],
            "треб_нишевые": rec["треб_нишевые"],
            "вилка": salary, "формат": fmt,
            "релевантность": relevance,
            "топ10": "",
            "source": src,
        })
        storage.mark_processed(resume, [vid])
        n += 1
    return n


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Применение триажа/классификации к данным")
    ap.add_argument("--resume", required=True, help="Слот резюме")
    ap.add_argument("--classified", default="",
                    help="JSON-массив классификации LLM (фаза research)")
    ap.add_argument("--search-dir", default=SEARCH_DIR)
    ap.add_argument("--triage", default="",
                    help="Путь к triage_{resume}.json (по умолчанию в search-dir)")
    ap.add_argument("--data-dir", default=None,
                    help="Каталог данных (по умолчанию <root>/data)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    ws = Workspace(user_id=1, data_dir=args.data_dir)
    try:
        errors: list[str] = []
        storage = ws.storage
        slots = list_slots(storage.load_resumes(), ws.config)
        if args.resume not in slots:
            print(json.dumps({"status": "error", "summary": {},
                              "errors": [f"неизвестный слот резюме: {args.resume}; "
                                         f"доступны: {', '.join(slots)}"]},
                             ensure_ascii=False))
            return 1
        triage_path = args.triage or os.path.join(
            args.search_dir, f"triage_{args.resume.lower()}.json")
        if not os.path.isfile(triage_path):
            print(json.dumps({"status": "error", "summary": {},
                              "errors": [f"нет triage-файла: {triage_path} "
                                         f"(сначала triage_vacancies.py)"]},
                             ensure_ascii=False))
            return 1
        try:
            with open(triage_path, encoding="utf-8") as f:
                triage = json.load(f)
        except Exception as e:
            print(json.dumps({"status": "error", "summary": {},
                              "errors": [f"ошибка чтения {triage_path}: {e}"]},
                             ensure_ascii=False))
            return 1

        created, updated, excluded_marked = pool_phase(triage, args.resume, storage)

        research = 0
        if args.classified:
            if not os.path.isfile(args.classified):
                errors.append(f"нет файла классификации: {args.classified}")
            else:
                try:
                    with open(args.classified, encoding="utf-8") as f:
                        classified = json.load(f)
                    if not isinstance(classified, list):
                        raise ValueError("ожидался JSON-массив")
                    details_by_id = load_details(args.search_dir, args.resume)
                    triage_by_id = {str(it.get("id", "")): it
                                    for it in triage.get("excluded", [])
                                    + triage.get("candidates", [])}
                    research = research_phase(classified, details_by_id,
                                              triage_by_id, args.resume, storage)
                except Exception as e:
                    errors.append(f"ошибка фазы research: {e}")

        summary = {"resume": args.resume, "pool_created": created,
                   "pool_updated": updated, "excluded_marked": excluded_marked,
                   "research": research}
        if args.json:
            print(json.dumps({"status": "ok" if not errors else "error",
                              "summary": summary, "errors": errors}, ensure_ascii=False))
        else:
            print(f"пул: создано {created}, обновлено {updated}, "
                  f"исключено(помечено) {excluded_marked}; research: {research}"
                  + (f"; ОШИБКИ: {'; '.join(errors)}" if errors else ""))
        return 1 if errors else 0
    finally:
        ws.close()


if __name__ == "__main__":
    sys.exit(main())
