"""Разбор PROFILE.md и проверки исключённых компаний (чистые функции).

Markdown-разбор (секции «Исключённые компании» / «Резюме») отделён от
источника данных: storage отдаёт текст профиля (CSV-режим) или уже
разобранные записи (SQL-режим), а matching — здесь.
"""
from __future__ import annotations

import re

STOPWORDS_COMPANY: frozenset[str] = frozenset({
    "ооо", "оао", "зао", "пао", "нко", "ип", "гк", "группа", "групп",
    "компания", "комп", "фирма", "холдинг", "центр", "лаб", "лаборатория",
    "digital", "софт", "айти", "ит", "и", "в", "на", "для", "с", "со",
    "из", "по", "о", "об", "или", "а", "но", "не", "при", "к", "у",
})


def norm_company(name: str | None) -> str:
    """Нормализация названия компании (lowercase, только буквы/цифры)."""
    s = (name or "").lower().strip()
    s = re.sub(r"[^a-zа-яё0-9]+", " ", s)
    return s.strip()


def core_tokens(name: str | None) -> list[str]:
    """Токены названия без стоп-слов."""
    s = norm_company(name)
    if not s:
        return []
    return [t for t in s.split() if t not in STOPWORDS_COMPANY]


def employer_id_of(text: str | None) -> str:
    """Первый номер работодателя (5+ цифр) в тексте или ''."""
    m = re.findall(r"\d{5,}", text or "")
    return m[0] if m else ""


def parse_excluded_companies(markdown_text: str) -> list[dict]:
    """Таблица «Исключённые компании» из текста PROFILE.md.

    Возвращает список словарей: {name, employer_id, reason, since}.
    """
    entries: list[dict] = []
    m = re.search(
        r"^##\s*Исключённые компании[^\n]*\n(.*?)(?=^##\s|\Z)",
        markdown_text or "", re.M | re.S,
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


def parse_resume_hashes(markdown_text: str) -> dict[str, str]:
    """Хэши резюме из таблицы «Резюме» в тексте PROFILE.md: {R1: hash, R2: hash}."""
    out: dict[str, str] = {}
    m = re.search(r"^##\s*Резюме[^\n]*\n(.*?)(?=^##\s|\Z)", markdown_text or "", re.M | re.S)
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


def company_is_excluded(company: str | None, entries: list[dict] | None = None) -> dict | None:
    """Возвращает совпавшую запись исключения или None.

    entries — список записей {name, employer_id, ...}; None -> ошибка вызова
    (в core источник записей всегда передаётся явно через storage).
    """
    if not company:
        return None
    if entries is None:
        return None
    c = norm_company(company)
    cid = employer_id_of(company)
    for e in entries:
        n = norm_company(e.get("name", ""))
        if not n:
            continue
        if c == n or c in n or n in c:
            return e
        ct, nt = set(core_tokens(company)), set(core_tokens(e.get("name", "")))
        if ct and nt and (ct <= nt or nt <= ct):
            return e
        if cid and e.get("employer_id") and cid == str(e["employer_id"]).strip():
            return e
    return None
