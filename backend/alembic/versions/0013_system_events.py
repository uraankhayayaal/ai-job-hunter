"""Мониторинг (этап 9, секция 3): таблица system_events (append-only журнал).

Ядро (open-core): требуется и для self-host — метрики (частота капч/ошибок
источников) и алерты (telegram/email) работают в обоих режимах.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-25

event_type: captcha / source_error / job_done / job_failed / alert_sent.
source — каноническое имя источника (hh/habr/getmatch/browser) или NULL.
user_id — пользователь, чей цикл породил событие (NULL — системные).
detail — свободный JSON (error-строка, resume, count). Только дописывать:
история для метрик и алертов.
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "system_events",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("source", sa.String(length=16)),
        sa.Column("user_id", sa.Integer()),
        sa.Column("detail", sa.JSON()),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index(
        "ix_system_events_created_at", "system_events", ["created_at"]
    )
    op.create_index(
        "ix_system_events_type_created",
        "system_events",
        ["event_type", "created_at"],
    )
    op.execute("UPDATE meta SET value = '0013' WHERE key = 'schema_version'")


def downgrade() -> None:
    op.drop_index("ix_system_events_type_created", table_name="system_events")
    op.drop_index("ix_system_events_created_at", table_name="system_events")
    op.drop_table("system_events")
    op.execute("UPDATE meta SET value = '0012' WHERE key = 'schema_version'")
