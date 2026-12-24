"""Абстрактный слой данных (CSV или SQL).

Каноническая строка — словарь с русскими ключами (см. core.models). Бэкенд
выбирается фабрикой get_storage() по Workspace (db_url задан -> SQL, иначе CSV).
"""
from __future__ import annotations

from abc import ABC, abstractmethod

from core.models import DEFAULT_SOURCE


class Storage(ABC):
    """Единый интерфейс доступа к данным (vacancies/applications/research/state/profile)."""

    # ---------------------------------------------------------------- вакансии
    @abstractmethod
    def load_vacancies(self, resume: str | None = None) -> list[dict]:
        """Все строки вакансий (resume=None -> все слоты). Строки с ключом source."""

    @abstractmethod
    def save_vacancies(self, rows: list[dict]) -> None:
        """Полная замена набора строк (по user_id)."""

    @abstractmethod
    def upsert_vacancy(self, row: dict) -> tuple[list[dict], bool]:
        """Обновить по ключу (source, id, резюме) или добавить. Пустые значения не
        затирают существующие. Возвращает (rows, created)."""

    @abstractmethod
    def find_vacancy(
        self, vacancy_id: str, resume: str, source: str = DEFAULT_SOURCE
    ) -> dict | None:
        """Строка вакансии по (id, резюме, source) или None."""

    # ---------------------------------------------------------------- отклики
    @abstractmethod
    def load_applications(self, resume: str | None = None) -> list[dict]: ...

    @abstractmethod
    def save_applications(self, rows: list[dict]) -> None: ...

    @abstractmethod
    def upsert_application(self, row: dict) -> tuple[list[dict], bool]:
        """Обновить по ключу (source, вакансия_id, резюме, дата) или добавить."""

    @abstractmethod
    def latest_application(self, vacancy_id: str) -> dict | None:
        """Последний отклик на вакансию (по дате) или None."""

    # ---------------------------------------------------------------- research
    @abstractmethod
    def load_research(self) -> list[dict]: ...

    @abstractmethod
    def append_research_event(self, event: dict) -> dict:
        """Дописать событие исследования (append-only)."""

    # ---------------------------------------------------------------- state
    @abstractmethod
    def load_state(self) -> dict:
        """Реестр обработанных ID: {version, updated, processed: {R1: [...], R2: [...]}}."""

    @abstractmethod
    def save_state(self, state: dict) -> None: ...

    @abstractmethod
    def mark_processed(self, resume: str, ids: list[str]) -> dict:
        """Добавить ID в реестр обработанных (без дублей, сохраняя порядок)."""

    # ---------------------------------------------------------------- профиль
    @abstractmethod
    def load_excluded_companies(self) -> list[dict]:
        """Список исключённых компаний: [{name, employer_id, reason, since}]."""

    @abstractmethod
    def load_resume_hashes(self) -> dict[str, str]:
        """Хэши резюме: {R1: hash, R2: hash}."""

    @abstractmethod
    def save_profile(
        self, excluded: list[dict], hashes: dict[str, str], raw: str = ""
    ) -> None:
        """Сохранить профиль (исключения + хэши резюме). В CSV-режиме — только raw."""

    # ---------------------------------------------------------------- резюме
    @abstractmethod
    def load_resumes(self) -> dict[str, dict]:
        """Слоты резюме: {slot: {role, resume_hash, keywords, title}}."""

    @abstractmethod
    def upsert_resume(
        self,
        slot: str,
        role: str | None = None,
        resume_hash: str | None = None,
        keywords: dict | None = None,
        title: str | None = None,
    ) -> dict:
        """Обновить/добавить слот резюме (по user_id + slot). Пустые значения не
        затирают существующие. Возвращает запись слота."""
