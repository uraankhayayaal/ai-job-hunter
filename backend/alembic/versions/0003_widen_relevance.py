"""Уширение relevance до TEXT (vacancies + vacancies_research).

Реальные данные содержат заметки в релевантности (до 50 символов),
что не помещалось в VARCHAR(16).

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-24

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column("vacancies", "relevance", type_=sa.Text(), existing_type=sa.String(16))
    op.alter_column(
        "vacancies_research", "relevance", type_=sa.Text(), existing_type=sa.String(16)
    )
    op.execute("UPDATE meta SET value = '0003' WHERE key = 'schema_version'")


def downgrade() -> None:
    op.alter_column(
        "vacancies_research", "relevance", type_=sa.String(16), existing_type=sa.Text()
    )
    op.alter_column("vacancies", "relevance", type_=sa.String(16), existing_type=sa.Text())
    op.execute("UPDATE meta SET value = '0002' WHERE key = 'schema_version'")
