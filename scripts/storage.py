#!/usr/bin/env python3
"""Единый слой работы с данными проекта (CSV/JSON) — только стандартная библиотека.

Все скрипты читают и пишут data/*.csv и data/state.json ТОЛЬКО через этот модуль,
чтобы никто не сломал колонки CSV и ключи.

Контракты:
  data/vacancies.csv          — ключ (id, резюме); одна строка на пару «вакансия × резюме»
  data/applications.csv       — ключ (вакансия_id, резюме, дата)
  data/vacancies_research.csv — append-only лог (без ограничения уникальности)
  data/state.json             — реестр обработанных ID: {version, updated, processed: {R1: [...], R2: [...]}}

API:
  load_vacancies() / save_vacancies(rows) / upsert_vacancy(row)
  load_applications() / save_applications(rows) / upsert_application(row)
  append_research_event(event)
  load_state() / save_state(state) / mark_processed(resume, ids)
  load_config() / load_excluded_companies() / company_is_excluded(name)
  load_resume_hashes()
  parse_date(s) / today_str() / add_days(s, n)
  advance_status(old, new, rank, terminal)
  atomic_write(path, text)

Скрипты-обёртки принимают --data-dir, чтобы тесты могли работать на копии данных.
"""
import csv
import io
import json
import os
import re
import tempfile
from datetime import date, datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(ROOT, "data")
CONFIG_PATH = os.path.join(ROOT, "config.json")
PROFILE_PATH = os.path.join(DATA_DIR, "PROFILE.md")

VACANCIES_FILE = "vacancies.csv"
APPLICATIONS_FILE = "applications.csv"
RESEARCH_FILE = "vacancies_research.csv"
STATE_FILE = "state.json"

# Контракты колонок (единый источник правды; validate_data.py использует свои,
# но схемы должны совпадать — при изменении менять оба).
VACANCIES_COLUMNS = [
    "id", "резюме", "найдено", "исследовано", "компания", "вакансия",
    "url", "вилка", "формат", "релевантность", "fit_score", "важное",
    "треб_общие", "треб_ключевые", "треб_нишевые", "статус", "топ10",
    "отклик", "повтор_не_ранее", "примечания",
]
APPLICATIONS_COLUMNS = [
    "вакансия_id", "резюме", "дата", "компания", "вакансия",
    "гипотеза", "кастомизация", "статус", "примечания",
]
RESEARCH_COLUMNS = [
    "дата", "id", "резюме", "компания", "вакансия",
    "треб_общие", "треб_ключевые", "треб_нишевые",
    "вилка", "формат", "релевантность", "топ10",
]

# Допустимые значения статусов (единый словарь для всех скриптов)
VACANCY_STATUSES = [
    "не просмотрена", "проанализирована", "рассматриваю",
    "отклик", "ответ", "собеседование", "оффер",
    "отказ", "закрыта", "отсеяна_авто",
]
APPLICATION_STATUSES = [
    "отправлен", "просмотрен", "приглашение", "собеседование",
    "оффер", "отказ",
]
RELEVANCE_VALUES = ["высокая", "средняя", "низкая", "не оценена"]

# Ранги статусов (единый источник для переходов «только вперёд»)
VACANCY_STATUS_RANK = {
    "не просмотрена": 0, "проанализирована": 1, "рассматриваю": 2,
    "отклик": 3, "ответ": 4, "собеседование": 5,
    "оффер": 6, "отказ": 6, "закрыта": 7, "отсеяна_авто": 7,
}
APPLICATION_STATUS_RANK = {
    "отправлен": 0, "просмотрен": 1, "приглашение": 2,
    "собеседование": 3, "оффер": 4, "отказ": 4,
}
TERMINAL_VACANCY_STATUSES = {"оффер", "отказ", "закрыта", "отсеяна_авто"}
TERMINAL_APPLICATION_STATUSES = {"оффер", "отказ"}

DATE_FORMATS = ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y")

STOPWORDS_COMPANY = {
    "ооо", "оао", "зао", "пао", "нко", "ип", "гк", "группа", "групп",
    "компания", "комп", "фирма", "холдинг", "центр", "лаб", "лаборатория",
    "digital", "софт", "айти", "ит", "и", "в", "на", "для", "с", "со",
    "из", "по", "о", "об", "или", "а", "но", "не", "при", "к", "у",
}


# ---------------------------------------------------------------- даты

def parse_date(s):
    """'YYYY-MM-DD' / 'DD.MM.YYYY' / 'DD/MM/YYYY' -> date или None."""
    s = (s or "").strip()
    if not s:
        return None
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    return None


def today_str():
    return date.today().isoformat()


def add_days(s, days):
    """Дата (строка/None) + N дней -> 'YYYY-MM-DD' (None/пусто -> сегодня + N)."""
    d = parse_date(s) if s else None
    if d is None:
        d = date.today()
    return (d + timedelta(days=days)).isoformat()


# ---------------------------------------------------------------- статусы

def advance_status(old, new, rank, terminal):
    """Переход только вперёд: вернуть новый статус или None (без изменений).

    - пустой/неизвестный new -> None;
    - old терминальный (оффер/отказ/...) -> None;
    - old пустой/неизвестный -> new;
    - иначе только если rank[new] > rank[old].
    """
    old = (old or "").strip()
    new = (new or "").strip()
    if not new or new not in rank:
        return None
    if old in terminal:
        return None
    if old not in rank:
        return new
    return new if rank[new] > rank[old] else None


# ---------------------------------------------------------------- атомарная запись

def atomic_write(path, text):
    """Запись в файл через временный файл + rename (атомарно, без полудога)."""
    path = os.path.abspath(path)
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".tmp_", suffix=".part")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _csv_text(columns, rows):
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=columns, extrasaction="ignore")
    w.writeheader()
    for r in rows:
        w.writerow({c: (r.get(c) or "") for c in columns})
    return buf.getvalue()


# ---------------------------------------------------------------- config

def load_config(path=CONFIG_PATH):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


# ---------------------------------------------------------------- PROFILE.md

def _norm_company(name):
    s = (name or "").lower().strip()
    s = re.sub(r"[^a-zа-яё0-9]+", " ", s)
    return s.strip()


def _core_tokens(name):
    s = _norm_company(name)
    if not s:
        return []
    return [t for t in s.split() if t not in STOPWORDS_COMPANY]


def _employer_id_of(text):
    m = re.findall(r"\d{5,}", text or "")
    return m[0] if m else ""


def load_excluded_companies(profile_path=PROFILE_PATH):
    """Таблица «Исключённые компании» из PROFILE.md.

    Возвращает список словарей: {name, employer_id, reason, since}.
    """
    entries = []
    if not os.path.exists(profile_path):
        return entries
    with open(profile_path, encoding="utf-8") as f:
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
        if cells[0].lower() in ("компания", "company") or set(cells[0]) <= set("-: "):
            continue
        entries.append({
            "name": cells[0],
            "employer_id": cells[1],
            "reason": cells[2] if len(cells) > 2 else "",
            "since": cells[3] if len(cells) > 3 else "",
        })
    return entries


def company_is_excluded(company, entries=None):
    """Возвращает совпавшую запись исключения из PROFILE.md или None."""
    if not company:
        return None
    if entries is None:
        entries = load_excluded_companies()
    c = _norm_company(company)
    cid = _employer_id_of(company)
    for e in entries:
        n = _norm_company(e["name"])
        if not n:
            continue
        if c == n or c in n or n in c:
            return e
        ct, nt = set(_core_tokens(company)), set(_core_tokens(e["name"]))
        if ct and nt and (ct <= nt or nt <= ct):
            return e
        if cid and e.get("employer_id") and cid == str(e["employer_id"]).strip():
            return e
    return None


def load_resume_hashes(profile_path=PROFILE_PATH):
    """Хэши резюме из таблицы «Резюме» в PROFILE.md: {R1: hash, R2: hash}."""
    out = {}
    if not os.path.exists(profile_path):
        return out
    with open(profile_path, encoding="utf-8") as f:
        text = f.read()
    m = re.search(r"^##\s*Резюме[^\n]*\n(.*?)(?=^##\s|\Z)", text, re.M | re.S)
    if not m:
        return out
    for line in m.group(1).splitlines():
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) < 2:
            continue
        key = cells[0].upper()
        if key not in ("R1", "R2"):
            continue
        hm = re.search(r"`([0-9a-f]{20,})`", cells[1])
        if hm:
            out[key] = hm.group(1)
    return out


# ---------------------------------------------------------------- state.json

def state_path(data_dir=DATA_DIR):
    return os.path.join(data_dir, STATE_FILE)


def load_state(data_dir=DATA_DIR):
    p = state_path(data_dir)
    if not os.path.exists(p):
        return {"version": 1, "updated": today_str(), "processed": {"R1": [], "R2": []}}
    try:
        with open(p, encoding="utf-8") as f:
            st = json.load(f)
    except Exception:
        return {"version": 1, "updated": today_str(), "processed": {"R1": [], "R2": []}}
    st.setdefault("version", 1)
    st.setdefault("updated", "")
    proc = st.setdefault("processed", {})
    for r in ("R1", "R2"):
        proc.setdefault(r, [])
    return st


def save_state(state, data_dir=DATA_DIR):
    state["updated"] = today_str()
    atomic_write(state_path(data_dir), json.dumps(state, ensure_ascii=False, indent=2) + "\n")


def mark_processed(resume, ids, data_dir=DATA_DIR):
    """Добавить ID в реестр обработанных (без дублей, сохраняя порядок)."""
    st = load_state(data_dir)
    seen = set(st["processed"].get(resume, []))
    for i in ids:
        i = str(i).strip()
        if i and i not in seen:
            st["processed"].setdefault(resume, []).append(i)
            seen.add(i)
    save_state(st, data_dir)
    return st


# ---------------------------------------------------------------- vacancies.csv

def vacancies_path(data_dir=DATA_DIR):
    return os.path.join(data_dir, VACANCIES_FILE)


def load_vacancies(data_dir=DATA_DIR):
    p = vacancies_path(data_dir)
    if not os.path.exists(p):
        return []
    with open(p, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def save_vacancies(rows, data_dir=DATA_DIR):
    atomic_write(vacancies_path(data_dir), _csv_text(VACANCIES_COLUMNS, rows))


def vacancy_key(row):
    return ((row.get("id") or "").strip(), (row.get("резюме") or "").strip())


def upsert_vacancy(row, data_dir=DATA_DIR):
    """Обновить строку по ключу (id, резюме) или добавить новую.

    Пустые значения НЕ затирают существующие (защита от случайного обнуления).
    Возвращает (rows, created: bool).
    """
    rows = load_vacancies(data_dir)
    k = vacancy_key(row)
    for i, r in enumerate(rows):
        if vacancy_key(r) == k:
            for col in VACANCIES_COLUMNS:
                v = (row.get(col) or "").strip()
                if v:
                    rows[i][col] = v
            save_vacancies(rows, data_dir)
            return rows, False
    rows.append({c: (row.get(c) or "").strip() for c in VACANCIES_COLUMNS})
    save_vacancies(rows, data_dir)
    return rows, True


def find_vacancy(vacancy_id, resume, data_dir=DATA_DIR):
    for r in load_vacancies(data_dir):
        if vacancy_key(r) == (str(vacancy_id).strip(), resume.strip()):
            return r
    return None


# ---------------------------------------------------------------- applications.csv

def applications_path(data_dir=DATA_DIR):
    return os.path.join(data_dir, APPLICATIONS_FILE)


def load_applications(data_dir=DATA_DIR):
    p = applications_path(data_dir)
    if not os.path.exists(p):
        return []
    with open(p, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def save_applications(rows, data_dir=DATA_DIR):
    atomic_write(applications_path(data_dir), _csv_text(APPLICATIONS_COLUMNS, rows))


def application_key(row):
    return (
        (row.get("вакансия_id") or "").strip(),
        (row.get("резюме") or "").strip(),
        (row.get("дата") or "").strip(),
    )


def upsert_application(row, data_dir=DATA_DIR):
    """Обновить строку по ключу (вакансия_id, резюме, дата) или добавить.

    Пустые значения НЕ затирают существующие. Возвращает (rows, created: bool).
    """
    rows = load_applications(data_dir)
    k = application_key(row)
    for i, r in enumerate(rows):
        if application_key(r) == k:
            for col in APPLICATIONS_COLUMNS:
                v = (row.get(col) or "").strip()
                if v:
                    rows[i][col] = v
            save_applications(rows, data_dir)
            return rows, False
    rows.append({c: (row.get(c) or "").strip() for c in APPLICATIONS_COLUMNS})
    save_applications(rows, data_dir)
    return rows, True


def latest_application(vacancy_id, data_dir=DATA_DIR):
    """Последний отклик на вакансию (по дате) или None."""
    best = None
    best_d = None
    for r in load_applications(data_dir):
        if (r.get("вакансия_id") or "").strip() != str(vacancy_id).strip():
            continue
        d = parse_date(r.get("дата"))
        if best is None or (d is not None and (best_d is None or d >= best_d)):
            best, best_d = r, d
    return best


# ---------------------------------------------------------------- vacancies_research.csv

def research_path(data_dir=DATA_DIR):
    return os.path.join(data_dir, RESEARCH_FILE)


def load_research(data_dir=DATA_DIR):
    p = research_path(data_dir)
    if not os.path.exists(p):
        return []
    with open(p, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def append_research_event(event, data_dir=DATA_DIR):
    """Дописать событие исследования (append-only). event — словарь по RESEARCH_COLUMNS."""
    p = research_path(data_dir)
    row = {c: (event.get(c) or "").strip() for c in RESEARCH_COLUMNS}
    if not os.path.exists(p):
        atomic_write(p, _csv_text(RESEARCH_COLUMNS, [row]))
    else:
        with open(p, "a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=RESEARCH_COLUMNS, extrasaction="ignore")
            w.writerow(row)
    return row


# ---------------------------------------------------------------- утилиты

def ensure_data_files(data_dir=DATA_DIR):
    """Создать пустые CSV с заголовками, если их нет (для свежего клона)."""
    if not os.path.exists(vacancies_path(data_dir)):
        save_vacancies([], data_dir)
    if not os.path.exists(applications_path(data_dir)):
        save_applications([], data_dir)
    if not os.path.exists(research_path(data_dir)):
        atomic_write(research_path(data_dir), _csv_text(RESEARCH_COLUMNS, []))


def main():
    """Самопроверка: показать сводку по data/ (без изменений)."""
    import argparse
    ap = argparse.ArgumentParser(description="Сводка по данным проекта (read-only)")
    ap.add_argument("--data-dir", default=DATA_DIR)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    vac = load_vacancies(args.data_dir)
    app = load_applications(args.data_dir)
    res = load_research(args.data_dir)
    st = load_state(args.data_dir)
    summary = {
        "vacancies": len(vac),
        "applications": len(app),
        "research_events": len(res),
        "processed": {r: len(st["processed"].get(r, [])) for r in ("R1", "R2")},
        "excluded_companies": len(load_excluded_companies()),
        "resume_hashes": sorted(load_resume_hashes().keys()),
    }
    if args.json:
        print(json.dumps({"status": "ok", "summary": summary, "errors": []}, ensure_ascii=False))
    else:
        for k, v in summary.items():
            print("%s: %s" % (k, v))


if __name__ == "__main__":
    main()
