"""Ручной источник: пользователь работает с вакансиями сам.

Все автоматические возможности не поддерживаются (SourceNotSupported) —
цикл не блокируется: статусы/отклики пользователь импортирует вручную.
"""
from __future__ import annotations

from core.sources.base import JobSource, SourceNotSupported
from core.sources.registry import register_source


@register_source("manual")
class ManualSource(JobSource):
    """Источник ручного режима (без автоматизации)."""

    name = "manual"

    @property
    def capabilities(self) -> dict[str, bool]:
        return {
            "search": False,
            "fetch_details": False,
            "apply": False,
            "sync_statuses": False,
            "boost": False,
            "chats": False,
            "resume": False,
        }

    def search(
        self, resume_slot: str, page: int = 0, per_page: int = 50, **kw: object
    ) -> list[dict]:
        raise SourceNotSupported(f"{self.name}: search не поддерживается (ручной режим)")

    def fetch_details(self, ids: list[str]) -> list[dict]:
        raise SourceNotSupported(
            f"{self.name}: fetch_details не поддерживается (ручной режим)"
        )
