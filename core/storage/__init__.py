"""Слой данных: фабрика + реэкспорт бэкендов.

SqlStorage импортируется лениво (внутри get_storage), чтобы импорт core.storage
не тянул sqlalchemy — личная пайплайн-обвязка работает на CSV-бэкенде без SQL.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from core.storage.base import Storage
from core.storage.csv import CsvStorage

if TYPE_CHECKING:
    from core.storage.sql import SqlStorage
    from core.workspace import Workspace

__all__ = ["Storage", "CsvStorage", "SqlStorage", "get_storage"]


def get_storage(ws: Workspace) -> Storage:
    """Выбор бэкенда по Workspace: задан db_url -> SQL, иначе CSV."""
    if ws.is_sql:
        from core.storage.sql import SqlStorage

        return SqlStorage(ws)
    return CsvStorage(ws)
