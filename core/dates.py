"""Даты: парсинг и арифметика (чистые функции, stdlib).

Единый формат вывода — ISO 'YYYY-MM-DD'. Входные форматы: 'YYYY-MM-DD',
'DD.MM.YYYY', 'DD/MM/YYYY'.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

DATE_FORMATS: tuple[str, ...] = ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y")


def parse_date(s: str | None) -> date | None:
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


def today_str() -> str:
    return date.today().isoformat()


def add_days(s: str | None, days: int) -> str:
    """Дата (строка/None) + N дней -> 'YYYY-MM-DD' (None/пусто -> сегодня + N)."""
    d = parse_date(s) if s else None
    if d is None:
        d = date.today()
    return (d + timedelta(days=days)).isoformat()
