"""Конвертация канонических строк core (русские ключи) в API-формат (англ. ключи).

Пагинация — простая (offset/limit) поверх уже загруженных строк: данные
личного продукта малы (сотни строк), COUNT-запросы не нужны.
"""
from __future__ import annotations

from core.models import APPLICATION_SQL, RESEARCH_SQL, VACANCY_SQL


def _clean(row: dict, mapping: dict[str, str]) -> dict:
    """Каноническая строка -> англ. ключи; пустые значения -> None."""
    out: dict = {}
    for rf, sc in mapping.items():
        v = row.get(rf, "")
        out[sc] = v if v not in ("", None) else None
    return out


def vacancy_to_api(row: dict) -> dict:
    d = _clean(row, VACANCY_SQL)
    fs = d.get("fit_score")
    d["fit_score"] = int(fs) if fs is not None else None
    return d


def application_to_api(row: dict) -> dict:
    return _clean(row, APPLICATION_SQL)


def research_to_api(row: dict) -> dict:
    return _clean(row, RESEARCH_SQL)


def paginate(items: list[dict], limit: int, offset: int) -> dict:
    total = len(items)
    return {
        "items": items[offset:offset + limit],
        "total": total,
        "limit": limit,
        "offset": offset,
    }
