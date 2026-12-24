"""Схемы REST API (Task 2): обновления вакансий/откликов, профиль, резюме."""
from __future__ import annotations

from pydantic import BaseModel, Field


class VacancyUpdate(BaseModel):
    """Обновление вакансии (PATCH). Статус — только вперёд (см. core.status)."""

    status: str | None = None
    notes: str | None = None
    relevance: str | None = None
    fit_score: int | None = Field(None, ge=1, le=10)
    top10: str | None = None
    important: str | None = None


class ApplicationUpdate(BaseModel):
    """Обновление отклика (PATCH). Статус — только вперёд."""

    status: str | None = None
    notes: str | None = None


class ProfileUpdate(BaseModel):
    """Обновление профиля (PUT). None-поля не меняются."""

    excluded_companies: list[dict] | None = None
    resume_hashes: dict[str, str] | None = None


class ResumeUpdate(BaseModel):
    """Обновление слота резюме (PUT). None-поля не меняются."""

    role: str | None = None
    resume_hash: str | None = None
    keywords: dict | None = None
    title: str | None = None
