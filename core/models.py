"""Модель данных: канонические схемы строк + маппинг на SQL (stdlib-only).

Строка — словарь с русскими ключами (каноническая форма, совпадает с колонками
CSV). SQL-бэкенд мапит их на английские snake_case-колонки через явные
маппинги. Ключ вакансии — (source, id, resume_slot); для hh.ru source='hh'.

Даты в канонической строке — ISO-строки 'YYYY-MM-DD'; SQL-слой парсит/форматирует.
fit_score — строка в канонической строке (как в CSV), Integer в SQL.

Table-объекты SQLAlchemy вынесены в core.sql_schema, чтобы этот модуль оставался
без SQL-зависимостей (личная пайплайн-обвязка импортирует core без sqlalchemy).
"""
from __future__ import annotations

from datetime import date

from core.dates import parse_date

DEFAULT_SOURCE = "hh"

# ------------------------------------------------------------------ схемы строк

# Канонические поля (русские ключи). CSV-колонки = каноника без source.
VACANCY_FIELDS: list[str] = [
    "source", "id", "резюме", "найдено", "исследовано", "компания", "вакансия",
    "url", "вилка", "формат", "релевантность", "fit_score", "важное",
    "треб_общие", "треб_ключевые", "треб_нишевые", "статус", "топ10",
    "отклик", "повтор_не_ранее", "примечания",
]
VACANCY_CSV_FIELDS: list[str] = [f for f in VACANCY_FIELDS if f != "source"]
VACANCY_KEY: tuple[str, ...] = ("source", "id", "резюме")

APPLICATION_FIELDS: list[str] = [
    "source", "вакансия_id", "резюме", "дата", "компания", "вакансия",
    "гипотеза", "кастомизация", "статус", "примечания",
]
APPLICATION_CSV_FIELDS: list[str] = [f for f in APPLICATION_FIELDS if f != "source"]
APPLICATION_KEY: tuple[str, ...] = ("source", "вакансия_id", "резюме", "дата")

RESEARCH_FIELDS: list[str] = [
    "source", "дата", "id", "резюме", "компания", "вакансия",
    "треб_общие", "треб_ключевые", "треб_нишевые",
    "вилка", "формат", "релевантность", "топ10",
]
RESEARCH_CSV_FIELDS: list[str] = [f for f in RESEARCH_FIELDS if f != "source"]


def vacancy_key(row: dict) -> tuple[str, str, str]:
    """Ключ вакансии: (source, id, резюме)."""
    return (
        (row.get("source") or DEFAULT_SOURCE).strip(),
        (row.get("id") or "").strip(),
        (row.get("резюме") or "").strip(),
    )


def application_key(row: dict) -> tuple[str, str, str, str]:
    """Ключ отклика: (source, вакансия_id, резюме, дата)."""
    return (
        (row.get("source") or DEFAULT_SOURCE).strip(),
        (row.get("вакансия_id") or "").strip(),
        (row.get("резюме") or "").strip(),
        (row.get("дата") or "").strip(),
    )


# ------------------------------------------------------------------ SQL-маппинг

# русский ключ -> английская колонка
VACANCY_SQL: dict[str, str] = {
    "source": "source",
    "id": "id",
    "резюме": "resume_slot",
    "найдено": "found_at",
    "исследовано": "researched_at",
    "компания": "company",
    "вакансия": "title",
    "url": "url",
    "вилка": "salary",
    "формат": "work_format",
    "релевантность": "relevance",
    "fit_score": "fit_score",
    "важное": "important",
    "треб_общие": "req_common",
    "треб_ключевые": "req_key",
    "треб_нишевые": "req_niche",
    "статус": "status",
    "топ10": "top10",
    "отклик": "applied_at",
    "повтор_не_ранее": "reapply_not_before",
    "примечания": "notes",
}
APPLICATION_SQL: dict[str, str] = {
    "source": "source",
    "вакансия_id": "vacancy_id",
    "резюме": "resume_slot",
    "дата": "applied_at",
    "компания": "company",
    "вакансия": "title",
    "гипотеза": "hypothesis",
    "кастомизация": "customization",
    "статус": "status",
    "примечания": "notes",
}
RESEARCH_SQL: dict[str, str] = {
    "source": "source",
    "дата": "date",
    "id": "vacancy_id",
    "резюме": "resume_slot",
    "компания": "company",
    "вакансия": "title",
    "треб_общие": "req_common",
    "треб_ключевые": "req_key",
    "треб_нишевые": "req_niche",
    "вилка": "salary",
    "формат": "work_format",
    "релевантность": "relevance",
    "топ10": "top10",
}

# Поля-даты (канонический ключ -> True). SQL хранит DATE, строка — ISO.
VACANCY_DATE_FIELDS: frozenset[str] = frozenset(
    {"найдено", "исследовано", "отклик", "повтор_не_ранее"})
APPLICATION_DATE_FIELDS: frozenset[str] = frozenset({"дата"})
RESEARCH_DATE_FIELDS: frozenset[str] = frozenset({"дата"})


def _int_or_none(v: object) -> int | None:
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------ конвертация

def vacancy_to_sql(row: dict) -> dict:
    """Каноническая строка -> значения SQL-колонок (без user_id)."""
    out: dict = {}
    for rf, sc in VACANCY_SQL.items():
        v = row.get(rf)
        if rf == "source":
            out[sc] = (v or "").strip() or DEFAULT_SOURCE
        elif rf in VACANCY_DATE_FIELDS:
            out[sc] = parse_date(v)
        elif rf == "fit_score":
            out[sc] = _int_or_none(v)
        else:
            out[sc] = (v or "").strip() if v is not None else None
    return out


def vacancy_from_sql(sql: dict) -> dict:
    """SQL-строка -> каноническая строка."""
    out: dict = {}
    for rf, sc in VACANCY_SQL.items():
        v = sql.get(sc)
        if rf in VACANCY_DATE_FIELDS:
            out[rf] = v.isoformat() if isinstance(v, date) else (v or "")
        elif rf == "fit_score":
            out[rf] = str(v) if v is not None else ""
        else:
            out[rf] = v or ""
    return out


def application_to_sql(row: dict) -> dict:
    out: dict = {}
    for rf, sc in APPLICATION_SQL.items():
        v = row.get(rf)
        if rf == "source":
            out[sc] = (v or "").strip() or DEFAULT_SOURCE
        elif rf in APPLICATION_DATE_FIELDS:
            out[sc] = parse_date(v)
        else:
            out[sc] = (v or "").strip() if v is not None else None
    return out


def application_from_sql(sql: dict) -> dict:
    out: dict = {}
    for rf, sc in APPLICATION_SQL.items():
        v = sql.get(sc)
        if rf in APPLICATION_DATE_FIELDS:
            out[rf] = v.isoformat() if isinstance(v, date) else (v or "")
        else:
            out[rf] = v or ""
    return out


def research_to_sql(row: dict) -> dict:
    out: dict = {}
    for rf, sc in RESEARCH_SQL.items():
        v = row.get(rf)
        if rf == "source":
            out[sc] = (v or "").strip() or DEFAULT_SOURCE
        elif rf in RESEARCH_DATE_FIELDS:
            out[sc] = parse_date(v)
        else:
            out[sc] = (v or "").strip() if v is not None else None
    return out


def research_from_sql(sql: dict) -> dict:
    out: dict = {}
    for rf, sc in RESEARCH_SQL.items():
        v = sql.get(sc)
        if rf in RESEARCH_DATE_FIELDS:
            out[rf] = v.isoformat() if isinstance(v, date) else (v or "")
        else:
            out[rf] = v or ""
    return out


# Table-объекты SQLAlchemy — в core.sql_schema (этот модуль stdlib-only).
