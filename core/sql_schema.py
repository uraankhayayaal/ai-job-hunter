"""SQL-схема core (SQLAlchemy Core): Table-объекты + core_metadata.

Отдельный модуль, чтобы core.models оставался stdlib-only (без sqlalchemy) —
личная пайплайн-обвязка (scripts → core) не требует SQL-зависимостей при импорте.
Таблицы создаются hand-written миграциями (backend/alembic), здесь — только
декларативное описание для запросов и create_all в тестах.
"""
from __future__ import annotations

from sqlalchemy import (
    JSON,
    Column,
    Date,
    DateTime,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    func,
)

from core.models import DEFAULT_SOURCE

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

core_metadata = MetaData(naming_convention=NAMING_CONVENTION)

vacancies = Table(
    "vacancies", core_metadata,
    Column("user_id", Integer(), primary_key=True),
    Column("source", String(16), primary_key=True),
    Column("id", String(64), primary_key=True),
    Column("resume_slot", String(8), primary_key=True),
    Column("found_at", Date()),
    Column("researched_at", Date()),
    Column("company", Text()),
    Column("title", Text()),
    Column("url", Text()),
    Column("salary", Text()),
    Column("work_format", Text()),
    Column("relevance", Text()),
    Column("fit_score", Integer()),
    Column("important", Text()),
    Column("req_common", Text()),
    Column("req_key", Text()),
    Column("req_niche", Text()),
    Column("status", String(32)),
    Column("top10", String(8)),
    Column("applied_at", Date()),
    Column("reapply_not_before", Date()),
    Column("notes", Text()),
    Column("created_at", DateTime(timezone=True), server_default=func.now()),
    Column("updated_at", DateTime(timezone=True),
           server_default=func.now(), onupdate=func.now()),
)
Index("ix_vacancies_status", vacancies.c.user_id, vacancies.c.status)
Index("ix_vacancies_top10", vacancies.c.user_id, vacancies.c.top10,
      vacancies.c.fit_score)

applications = Table(
    "applications", core_metadata,
    Column("user_id", Integer(), primary_key=True),
    Column("source", String(16), primary_key=True),
    Column("vacancy_id", String(64), primary_key=True),
    Column("resume_slot", String(8), primary_key=True),
    Column("applied_at", Date(), primary_key=True),
    Column("company", Text()),
    Column("title", Text()),
    Column("hypothesis", Text()),
    Column("customization", Text()),
    Column("status", String(32)),
    Column("notes", Text()),
    Column("created_at", DateTime(timezone=True), server_default=func.now()),
    Column("updated_at", DateTime(timezone=True),
           server_default=func.now(), onupdate=func.now()),
)
Index("ix_applications_status", applications.c.user_id, applications.c.status)

vacancies_research = Table(
    "vacancies_research", core_metadata,
    Column("id", Integer(), primary_key=True, autoincrement=True),
    Column("user_id", Integer(), nullable=False),
    Column("source", String(16), nullable=False, server_default=DEFAULT_SOURCE),
    Column("date", Date()),
    Column("vacancy_id", String(64)),
    Column("resume_slot", String(8)),
    Column("company", Text()),
    Column("title", Text()),
    Column("req_common", Text()),
    Column("req_key", Text()),
    Column("req_niche", Text()),
    Column("salary", Text()),
    Column("work_format", Text()),
    Column("relevance", Text()),
    Column("top10", String(8)),
    Column("created_at", DateTime(timezone=True), server_default=func.now()),
)
Index("ix_research_user", vacancies_research.c.user_id, vacancies_research.c.date)

state = Table(
    "state", core_metadata,
    Column("user_id", Integer(), primary_key=True),
    Column("resume_slot", String(8), primary_key=True),
    Column("vacancy_id", String(64), primary_key=True),
    Column("processed_at", DateTime(timezone=True), server_default=func.now()),
)

profile = Table(
    "profile", core_metadata,
    Column("user_id", Integer(), primary_key=True),
    Column("excluded_companies", JSON()),
    Column("resume_hashes", JSON()),
    Column("raw_markdown", Text()),
    Column("updated_at", DateTime(timezone=True),
           server_default=func.now(), onupdate=func.now()),
)

resumes = Table(
    "resumes", core_metadata,
    Column("user_id", Integer(), primary_key=True),
    Column("slot", String(8), primary_key=True),
    Column("role", String(32)),
    Column("resume_hash", String(128)),
    Column("keywords", JSON()),
    Column("title", Text()),
    Column("visibility", String(32)),
    Column("last_boosted_at", DateTime(timezone=True)),
    Column("updated_at", DateTime(timezone=True),
           server_default=func.now(), onupdate=func.now()),
)

resumes_history = Table(
    "resumes_history", core_metadata,
    Column("id", Integer(), primary_key=True, autoincrement=True),
    Column("user_id", Integer(), nullable=False),
    Column("slot", String(8)),
    Column("cycle", String(32)),
    Column("changed", Text()),
    Column("hypothesis", Text()),
    Column("impact", Text()),
    Column("created_at", DateTime(timezone=True), server_default=func.now()),
)
Index("ix_resumes_history_user", resumes_history.c.user_id, resumes_history.c.created_at)

cycles = Table(
    "cycles", core_metadata,
    Column("id", Integer(), primary_key=True, autoincrement=True),
    Column("user_id", Integer(), nullable=False),
    Column("started_at", Date()),
    Column("ended_at", Date()),
    Column("summary", Text()),
    Column("metrics", JSON()),
    Column("created_at", DateTime(timezone=True), server_default=func.now()),
)
Index("ix_cycles_user", cycles.c.user_id, cycles.c.started_at)

jobs = Table(
    "jobs", core_metadata,
    Column("id", Integer(), primary_key=True, autoincrement=True),
    Column("user_id", Integer(), nullable=False),
    Column("type", String(32), nullable=False, server_default="cycle"),
    Column("status", String(32), nullable=False, server_default="pending"),
    Column("attempt", Integer(), nullable=False, server_default="1"),
    Column("max_attempts", Integer(), nullable=False, server_default="3"),
    Column("current_step", String(32)),
    Column("params", JSON()),
    Column("result", JSON()),
    Column("error", Text()),
    Column("created_at", DateTime(timezone=True), server_default=func.now()),
    Column("started_at", DateTime(timezone=True)),
    Column("finished_at", DateTime(timezone=True)),
)
Index("ix_jobs_user_status", jobs.c.user_id, jobs.c.status)
Index("ix_jobs_user_created", jobs.c.user_id, jobs.c.created_at)

job_events = Table(
    "job_events", core_metadata,
    Column("id", Integer(), primary_key=True, autoincrement=True),
    Column("job_id", Integer(), nullable=False),
    Column("event_type", String(32), nullable=False),
    Column("data", JSON()),
    Column("created_at", DateTime(timezone=True), server_default=func.now()),
)
Index("ix_job_events_job", job_events.c.job_id, job_events.c.id)

# --- LLM Gateway (BYO): per-user провайдер + учёт токенов
# Ключ шифруется (Fernet) и хранится в api_key_encrypted; в открытом виде
# нигде не логируется. llm_usage — дневной счётчик токенов на пользователя
# (для per-user лимита и детерминированного режима).
user_llm = Table(
    "user_llm", core_metadata,
    Column("user_id", Integer(), primary_key=True),
    Column("provider", String(32), nullable=False, server_default="openai"),
    Column("base_url", Text()),
    Column("model", Text()),
    Column("api_key_encrypted", Text()),
    Column("updated_at", DateTime(timezone=True),
           server_default=func.now(), onupdate=func.now()),
)

llm_usage = Table(
    "llm_usage", core_metadata,
    Column("user_id", Integer(), primary_key=True),
    Column("date", Date(), primary_key=True),
    Column("tokens", Integer(), nullable=False, server_default="0"),
    Column("updated_at", DateTime(timezone=True),
           server_default=func.now(), onupdate=func.now()),
)

# --- Настройки пользователя (этап 3, Task 2): вилка, ключевые слова триажа,
# тумблеры источников. Пер-строчные параметры процесса (per-user override
# общего config.json).
user_settings = Table(
    "user_settings", core_metadata,
    Column("user_id", Integer(), primary_key=True),
    Column("salary_range", Text()),
    Column("triage_keywords", JSON()),
    Column("sources", JSON()),
    Column("updated_at", DateTime(timezone=True),
           server_default=func.now(), onupdate=func.now()),
)

# --- Privacy-аналитика (этап 6): self-hosted счётчик событий. Только
# event_type + path — без IP, cookie, user_id (приватность по дизайну).
analytics_events = Table(
    "analytics_events", core_metadata,
    Column("id", Integer(), primary_key=True, autoincrement=True),
    Column("event_type", String(64), nullable=False),
    Column("path", String(512), nullable=False, server_default=""),
    Column("created_at", DateTime(timezone=True),
           nullable=False, server_default=func.now()),
)
Index("ix_analytics_events_created_at", analytics_events.c.created_at)

# --- Биллинг (этап 9): подписка пользователя (trial/pro). Лимиты по тарифу:
# trial — 1 резюме, 1 день; pro — 10 резюме, безлимит. Цена — в SaaS-слое
# (backend/app/config.py), ядро хранит только состояние подписки.
subscription = Table(
    "subscription", core_metadata,
    Column("user_id", Integer(), primary_key=True),
    Column("tier", String(16), nullable=False, server_default="trial"),
    Column("trial_started_at", DateTime(timezone=True)),
    Column("trial_ends_at", DateTime(timezone=True)),
    Column("pro_started_at", DateTime(timezone=True)),
    Column("pro_renews_at", DateTime(timezone=True)),
    Column("status", String(16), nullable=False, server_default="active"),
    Column("created_at", DateTime(timezone=True),
           nullable=False, server_default=func.now()),
    Column("updated_at", DateTime(timezone=True),
           nullable=False, server_default=func.now(), onupdate=func.now()),
)

# --- Биллинг (этап 9, инкремент 2): баланс токенов LLM на пользователя.
# Платформа списывает токены за использование дефолтной модели; начисляется
# при trial/pro (и топ-апами). Одна строка на user_id.
token_balance = Table(
    "token_balance", core_metadata,
    Column("user_id", Integer(), primary_key=True),
    Column("tokens", Integer(), nullable=False, server_default="0"),
    Column("updated_at", DateTime(timezone=True),
           server_default=func.now(), onupdate=func.now()),
)

# --- Биллинг (этап 9, инкремент 3): обработанные платежи ЮKassa. Webhook —
# at-least-once (ретраи шлюза), дедуп по payment_id делает обработку
# идемпотентной (pro-активация и топ-апы токенов не начисляются дважды).
processed_payments = Table(
    "processed_payments", core_metadata,
    Column("payment_id", String(64), primary_key=True),
    Column("user_id", Integer(), nullable=False),
    Column("purpose", String(32), nullable=False, server_default=""),
    Column("processed_at", DateTime(timezone=True),
           nullable=False, server_default=func.now()),
)

# --- Биллинг (этап 9, инкремент 5): фискальные чеки ЮKassa (54-ФЗ).
# Один чек на payment_id (дедуп по нему, как у processed_payments). status —
# статус чека ЮKassa (processing/sent/failed); fiscal_* — данные из
# fiscal_document (номер/дата/FNS) для подтверждения и отчётности.
receipts = Table(
    "receipts", core_metadata,
    Column("payment_id", String(64), primary_key=True),
    Column("user_id", Integer(), nullable=False),
    Column("receipt_id", String(64)),
    Column("status", String(16), nullable=False, server_default="pending"),
    Column("fiscal_number", String(64)),
    Column("fiscal_date", DateTime(timezone=True)),
    Column("iin", String(32)),
    Column("fpr", String(64)),
    Column("error", Text()),
    Column("created_at", DateTime(timezone=True),
           nullable=False, server_default=func.now()),
    Column("updated_at", DateTime(timezone=True),
           nullable=False, server_default=func.now(), onupdate=func.now()),
)

# --- Мониторинг (этап 9, секция 3): append-only журнал событий системы.
# event_type: captcha / source_error / job_done / job_failed / alert_sent.
# source — каноническое имя источника (hh/habr/getmatch/browser) или NULL
# (не определено). user_id — пользователь, чей цикл породил событие (NULL —
# системные события). detail — свободный JSON (error-строка, resume, count).
# Только дописывать: история для метрик (частота капч/ошибок) и алертов.
system_events = Table(
    "system_events", core_metadata,
    Column("id", Integer(), primary_key=True, autoincrement=True),
    Column("event_type", String(32), nullable=False),
    Column("source", String(16)),
    Column("user_id", Integer()),
    Column("detail", JSON()),
    Column("created_at", DateTime(timezone=True),
           nullable=False, server_default=func.now()),
)
Index("ix_system_events_created_at", system_events.c.created_at)
Index(
    "ix_system_events_type_created",
    system_events.c.event_type, system_events.c.created_at,
)

__all__ = [
    "NAMING_CONVENTION",
    "core_metadata",
    "vacancies",
    "applications",
    "vacancies_research",
    "state",
    "profile",
    "resumes",
    "resumes_history",
    "cycles",
    "jobs",
    "job_events",
    "user_llm",
    "llm_usage",
    "user_settings",
    "analytics_events",
    "subscription",
    "token_balance",
    "processed_payments",
    "receipts",
    "system_events",
]
