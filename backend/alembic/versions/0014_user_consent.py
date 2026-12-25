"""Согласие на обработку ПДн (152-ФЗ): колонки users.consent_at / consent_tos_version.

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-25

consent_at — момент фиксации согласия при регистрации; consent_tos_version —
версия ToS, с которой дано согласие (для отслеживания изменений условий).
NULL — пользователи, зарегистрированные до миграции (согласие подразумевается
регистрацией, см. ToS §3).
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("consent_at", sa.DateTime(timezone=True)),
    )
    op.add_column("users", sa.Column("consent_tos_version", sa.String(length=32)))
    op.execute("UPDATE meta SET value = '0014' WHERE key = 'schema_version'")


def downgrade() -> None:
    op.drop_column("users", "consent_tos_version")
    op.drop_column("users", "consent_at")
    op.execute("UPDATE meta SET value = '0013' WHERE key = 'schema_version'")
