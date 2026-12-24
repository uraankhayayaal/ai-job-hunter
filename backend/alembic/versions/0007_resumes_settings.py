"""Resumes (visibility/boost) + user_settings (вилка, ключевые слова, источники).

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-24

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("resumes", sa.Column("visibility", sa.String(length=32)))
    op.add_column(
        "resumes",
        sa.Column("last_boosted_at", sa.DateTime(timezone=True)),
    )

    op.create_table(
        "user_settings",
        sa.Column("user_id", sa.Integer(), primary_key=True),
        sa.Column("salary_range", sa.Text()),
        sa.Column("triage_keywords", sa.JSON()),
        sa.Column("sources", sa.JSON()),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )

    op.execute("UPDATE meta SET value = '0007' WHERE key = 'schema_version'")


def downgrade() -> None:
    op.drop_table("user_settings")
    op.drop_column("resumes", "last_boosted_at")
    op.drop_column("resumes", "visibility")
    op.execute("UPDATE meta SET value = '0006' WHERE key = 'schema_version'")
