"""Биллинг (этап 9, инкремент 3): таблица processed_payments (дедуп webhook).

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-25

Webhook ЮKassa — at-least-once (ретраи шлюза); дедуп по payment_id делает
обработку идемпотентной: pro-активация и топ-апы токенов не начисляются
дважды при повторной доставке того же события.
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "processed_payments",
        sa.Column("payment_id", sa.String(length=64), primary_key=True),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("purpose", sa.String(length=32), nullable=False, server_default=""),
        sa.Column(
            "processed_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.execute("UPDATE meta SET value = '0011' WHERE key = 'schema_version'")


def downgrade() -> None:
    op.drop_table("processed_payments")
    op.execute("UPDATE meta SET value = '0010' WHERE key = 'schema_version'")
