"""Workspace — контекст данных пользователя.

Связывает user_id с источником данных: CSV-файлы в data_dir (личная/legacy-режим)
или Postgres по db_url (multi-user). config.json общий, лежит в корне репозитория.
"""
from __future__ import annotations

import json
from functools import cached_property
from pathlib import Path

from core.storage import Storage, get_storage

DEFAULT_ROOT = Path(__file__).resolve().parent.parent  # корень репозитория


class Workspace:
    def __init__(
        self,
        user_id: int,
        root: str | Path | None = None,
        data_dir: str | Path | None = None,
        db_url: str | None = None,
    ):
        self.user_id = int(user_id)
        self.root = root
        self.data_dir = data_dir
        self.db_url = db_url

    # ------------------------------------------------------------- режимы
    @property
    def is_sql(self) -> bool:
        return self.db_url is not None

    @property
    def root_path(self) -> Path:
        return Path(self.root) if self.root else DEFAULT_ROOT

    @property
    def data_dir_path(self) -> Path:
        if self.data_dir:
            return Path(self.data_dir)
        return self.root_path / "data"

    # ------------------------------------------------------------- конфиг
    @cached_property
    def config(self) -> dict:
        p = self.root_path / "config.json"
        try:
            with open(p, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    # ------------------------------------------------------------- данные
    @cached_property
    def storage(self) -> Storage:
        return get_storage(self)

    def close(self) -> None:
        st = self.__dict__.get("storage")
        if st is not None and hasattr(st, "close"):
            st.close()
