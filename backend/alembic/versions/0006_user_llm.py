"""LLM Gateway (BYO, этап 3, Task 4): таблицы user_llm + llm_usage.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-24

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "user_llm",
        sa.Column("user_id", sa.Integer(), primary_key=True),
        sa.Column(
            "provider",
            sa.String(length=32),
            nullable=False,
            server_default="openai",
        ),
        sa.Column("base_url", sa.Text()),
        sa.Column("model", sa.Text()),
        sa.Column("api_key_encrypted", sa.Text()),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )

    op.create_table(
        "llm_usage",
        sa.Column("user_id", sa.Integer(), primary_key=True),
        sa.Column("date", sa.Date(), primary_key=True),
        sa.Column("tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )

    op.execute("UPDATE meta SET value = '0006' WHERE key = 'schema_version'")


def downgrade() -> None:
    op.drop_table("llm_usage")
    op.drop_table("user_llm")
    op.execute("UPDATE meta SET value = '0005' WHERE key = 'schema_version'")
