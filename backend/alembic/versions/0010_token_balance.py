"""Биллинг (этап 9, инкремент 2): таблица token_balance (баланс токенов LLM).

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-25

Одна строка на user_id. Платформа списывает токены за использование дефолтной
модели; начисляется при trial/pro (и топ-апами).
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "token_balance",
        sa.Column("user_id", sa.Integer(), primary_key=True),
        sa.Column("tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
        ),
    )
    op.execute("UPDATE meta SET value = '0010' WHERE key = 'schema_version'")


def downgrade() -> None:
    op.drop_table("token_balance")
    op.execute("UPDATE meta SET value = '0009' WHERE key = 'schema_version'")
