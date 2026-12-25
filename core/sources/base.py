"""Абстракция источника вакансий (JobSource, мульти-сурсность).

Общая схема данных: колонка `source`, ключ `(source, id)`. fit_score и 3 слоя
требований — source-agnostic (заполняются классификатором, не источником).

Item поиска и detail вакансии используют устойчивые поля (совместимы с
details_{resume}_*.json, которые читает apply_triage):
  - search item: {id, source, company, title, url, salary}
  - detail:      {id, source, company, title, url, salary, loc, cond, remote,
                  req, resp, offer, skills}

Опциональные возможности (apply/sync_statuses/boost/chats/resume_*) по
умолчанию не поддерживаются и бросают SourceNotSupported — цикл переходит в
ручной режим и не блокируется.
"""
from __future__ import annotations

from abc import ABC, abstractmethod

DEFAULT_SOURCE = "hh"

SEARCH_FIELDS = ("id", "source", "company", "title", "url", "salary")
DETAIL_FIELDS = ("id", "source", "company", "title", "url", "salary",
                 "loc", "cond", "remote", "req", "resp", "offer", "skills")


class SourceError(Exception):
    """Ошибка источника (сеть, HTTP, парсинг)."""


class SourceNotSupported(SourceError):
    """Возможность не поддерживается источником -> ручной режим."""


class CaptchaError(SourceError):
    """Капча на источнике: нужен ручной ввод (VNC/noVNC), затем retry.

    Глобальный блок сессии — цикл останавливается (job -> needs_captcha)."""


class ReloginRequiredError(SourceError):
    """Сессия hh.ru истекла: требуется повторный логин (уведомление в ЛК).

    Мутации (apply/boost/chats/sync_statuses) детектят редирект на страницу
    логина; пробник check_session() возвращает logged_in=False. Отклик/поднятие
    не выполняются — пользователю предлагается войти заново."""


class JobSource(ABC):
    """Протокол источника вакансий.

    `api_version` — версия контракта, которую реализует адаптер (по умолчанию
    текущая; см. `core.sources.registry.SOURCE_API_VERSION`). Ядро инстанцирует
    только адаптеры с версией из `SUPPORTED_API_VERSIONS`.
    """

    name: str = "abstract"
    api_version: str = "1"

    @property
    @abstractmethod
    def capabilities(self) -> dict[str, bool]:
        """Поддерживаемые возможности: search/fetch_details/apply/sync_statuses/
        boost/chats/resume."""

    @abstractmethod
    def search(self, resume_slot: str, page: int = 0, per_page: int = 50,
               **kw: object) -> list[dict]:
        """Поиск вакансий по резюме-слоту. Список search-item общей схемы."""

    @abstractmethod
    def fetch_details(self, ids: list[str]) -> list[dict]:
        """Детали вакансий по ID. Список detail-объектов общей схемы."""

    # --- опциональные возможности (ручной режим по умолчанию) ---------------

    def apply(self, vacancy_id: str, resume_slot: str, letter: str = "",
              **kw: object) -> dict:
        """Отклик на вакансию. По умолчанию — не поддерживается."""
        raise SourceNotSupported(f"{self.name}: apply не поддерживается")

    def sync_statuses(self, **kw: object) -> dict:
        """Синхронизация статусов откликов (переговоры). По умолчанию — нет."""
        raise SourceNotSupported(f"{self.name}: sync_statuses не поддерживается")

    def resume_text(self, resume_slot: str) -> str:
        """Текст резюме для слота. По умолчанию — не поддерживается."""
        raise SourceNotSupported(f"{self.name}: resume_text не поддерживается")

    def resume_title(self, resume_slot: str) -> str:
        """Название резюме для слота. По умолчанию — не поддерживается."""
        raise SourceNotSupported(f"{self.name}: resume_title не поддерживается")

    def resume_hash(self, resume_slot: str) -> str:
        """Hash резюме hh.ru для слота. По умолчанию — не поддерживается."""
        raise SourceNotSupported(f"{self.name}: resume_hash не поддерживается")

    def boost(self, resume_slots: list[str]) -> dict:
        """Поднятие резюме. По умолчанию — не поддерживается."""
        raise SourceNotSupported(f"{self.name}: boost не поддерживается")

    def chats(self, ids: list[str]) -> dict:
        """Чаты по вакансиям. По умолчанию — не поддерживается."""
        raise SourceNotSupported(f"{self.name}: chats не поддерживается")
