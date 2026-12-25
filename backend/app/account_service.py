"""Удаление аккаунта (152-ФЗ): каскадное удаление всех данных пользователя.

Право субъекта ПДн на удаление (ст. 21 152-ФЗ). Удаляет строку пользователя и
все связанные данные по user_id. Вызывается внутри транзакции (сессия
коммитится в teardown get_session; при ошибке — откат).
"""
from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from core.sql_schema import (
    applications,
    cycles,
    job_events,
    jobs,
    llm_usage,
    processed_payments,
    profile,
    receipts,
    resumes,
    resumes_history,
    state,
    subscription,
    system_events,
    token_balance,
    user_llm,
    user_settings,
    vacancies,
    vacancies_research,
)

# Таблицы с колонкой user_id (прямое удаление по user_id).
_USER_ID_TABLES = (
    vacancies,
    applications,
    vacancies_research,
    state,
    profile,
    resumes,
    resumes_history,
    cycles,
    jobs,
    user_llm,
    llm_usage,
    user_settings,
    subscription,
    token_balance,
    processed_payments,
    receipts,
    system_events,
)


def delete_account_data(session: Session, user_id: int) -> None:
    """Удалить все данные пользователя по user_id (без самой строки users).

    job_events связан с jobs через job_id — удаляется первым (по подзапросу).
    Порядок остальных таблиц не важен (между core-таблицами нет FK).
    """
    job_ids = select(jobs.c.id).where(jobs.c.user_id == user_id)
    session.execute(delete(job_events).where(job_events.c.job_id.in_(job_ids)))
    for table in _USER_ID_TABLES:
        session.execute(delete(table).where(table.c.user_id == user_id))
