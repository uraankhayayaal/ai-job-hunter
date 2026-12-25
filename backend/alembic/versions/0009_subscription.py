"""Биллинг (этап 9): таблица subscription (подписка trial/pro на пользователя).

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-25

Одна строка на user_id. tier: trial (1 резюме, 1 день) / pro (10 резюме,
безлимит). status: active / expired. Цена — в SaaS-слое, здесь только
состояние подписки и метки дат (trial/pro).
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "subscription",
        sa.Column("user_id", sa.Integer(), primary_key=True),
        sa.Column("tier", sa.String(length=16), nullable=False, server_default="trial"),
        sa.Column("trial_started_at", sa.DateTime(timezone=True)),
        sa.Column("trial_ends_at", sa.DateTime(timezone=True)),
        sa.Column("pro_started_at", sa.DateTime(timezone=True)),
        sa.Column("pro_renews_at", sa.DateTime(timezone=True)),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="active"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.execute("UPDATE meta SET value = '0009' WHERE key = 'schema_version'")


def downgrade() -> None:
    op.drop_table("subscription")
    op.execute("UPDATE meta SET value = '0008' WHERE key = 'schema_version'")
