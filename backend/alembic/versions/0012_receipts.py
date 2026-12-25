"""Биллинг (этап 9, инкремент 5): таблица receipts (фискальные чеки 54-ФЗ).

SaaS-надстройка (open-core): не требуется для self-host — отключается
флагом BILLING_ENABLED=false (владелец безлимитен).

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-25

Один чек на payment_id (дедуп по нему, как у processed_payments). status —
статус чека ЮKassa (processing/sent/failed); fiscal_* — данные из
fiscal_document (номер/дата/FNS) для подтверждения и отчётности.
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "receipts",
        sa.Column("payment_id", sa.String(length=64), primary_key=True),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("receipt_id", sa.String(length=64)),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="pending"),
        sa.Column("fiscal_number", sa.String(length=64)),
        sa.Column("fiscal_date", sa.DateTime(timezone=True)),
        sa.Column("iin", sa.String(length=32)),
        sa.Column("fpr", sa.String(length=64)),
        sa.Column("error", sa.Text()),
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
    op.execute("UPDATE meta SET value = '0012' WHERE key = 'schema_version'")


def downgrade() -> None:
    op.drop_table("receipts")
    op.execute("UPDATE meta SET value = '0011' WHERE key = 'schema_version'")
