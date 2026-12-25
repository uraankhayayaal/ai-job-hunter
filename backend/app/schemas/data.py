"""Схемы REST API (Task 2/3): обновления вакансий/откликов, профиль, резюме, джобы."""
from __future__ import annotations

from typing import Literal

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
    """Обновление слота резюме (PUT /resumes/{slot})."""

    role: str | None = None
    resume_hash: str | None = None
    keywords: dict[str, list[str]] | None = None
    title: str | None = None
    visibility: str | None = None


class ResumeHistoryEntry(BaseModel):
    """Запись в историю правок резюме (POST /resumes/{slot}/history)."""

    cycle: str | None = None
    changed: str = ""
    hypothesis: str = ""
    impact: str | None = None


class SettingsUpdate(BaseModel):
    """Обновление настроек пользователя (PUT /settings/preferences)."""

    salary_range: str | None = None
    triage_keywords: dict | None = None
    sources: dict[str, bool] | None = None


class HHResumeRef(BaseModel):
    """Ссылка на резюме hh.ru для подключения (hash обязателен)."""

    hash: str = Field(min_length=1, description="Hash резюме hh.ru")
    title: str | None = None
    role: str | None = None


class HHConnectRequest(BaseModel):
    """Подключение hh.ru (POST /hh/connection): hash резюме на слот."""

    resumes: dict[str, HHResumeRef] = Field(
        default_factory=dict,
        description="Слот (R1/R2) -> {hash, title?, role?}; hash обязателен",
    )


class ApplyRequest(BaseModel):
    """Отклик на вакансию (POST /vacancies/{id}/apply)."""

    resume: Literal["R1", "R2"] = Field(..., description="Слот резюме")
    letter: str = Field("", description="Сопроводительное письмо")
    hypothesis: str = Field("", description="Гипотеза (зачем отклик)")
    customization: str = Field("", description="Что адаптировали")
    manual: bool = Field(
        False,
        description=(
            "Ручной режим: отклик сделан пользователем на сайте, "
            "source.apply не вызывается (guard + фиксация в БД)"
        ),
    )


class StartJobRequest(BaseModel):
    """Запуск фонового джоба (POST /jobs). Сейчас только тип «cycle»."""

    type: Literal["cycle"] = "cycle"
    resumes: list[str] | None = Field(
        None, description="Слоты резюме (R1/R2); None -> все активные"
    )
    top: int | None = Field(None, ge=1, le=50, description="Размер топ-N на резюме")


class LLMSettingsUpdate(BaseModel):
    """Обновление настроек LLM (PUT /settings/llm). None-поля не меняются."""

    provider: Literal["openai", "anthropic"] | None = None
    base_url: str | None = None
    model: str | None = None
    api_key: str | None = Field(
        None,
        description=(
            "Ключ в открытом виде; шифруется при сохранении. "
            "null = не менять существующий, \"\" = очистить"
        ),
    )


class LLMTestRequest(BaseModel):
    """Тестовый вызов (POST /settings/llm/test). None-поля — из сохранённых."""

    provider: Literal["openai", "anthropic"] | None = None
    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None


class AnalyticsEventRequest(BaseModel):
    """Privacy-событие (POST /analytics/event). Без PII: только тип + путь."""

    event_type: str = Field(..., min_length=1, max_length=64)
    path: str = Field("", max_length=512)
