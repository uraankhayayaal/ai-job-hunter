"""Core-таблицы домена (этап 2): vacancies, applications, research, state,
profile, resumes, resumes_history, cycles. Все изолированы по user_id.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-24

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # ---------------------------------------------------------------- vacancies
    op.create_table(
        "vacancies",
        sa.Column("user_id", sa.Integer(), primary_key=True),
        sa.Column("source", sa.String(length=16), primary_key=True),
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("resume_slot", sa.String(length=8), primary_key=True),
        sa.Column("found_at", sa.Date()),
        sa.Column("researched_at", sa.Date()),
        sa.Column("company", sa.Text()),
        sa.Column("title", sa.Text()),
        sa.Column("url", sa.Text()),
        sa.Column("salary", sa.Text()),
        sa.Column("work_format", sa.Text()),
        sa.Column("relevance", sa.String(length=16)),
        sa.Column("fit_score", sa.Integer()),
        sa.Column("important", sa.Text()),
        sa.Column("req_common", sa.Text()),
        sa.Column("req_key", sa.Text()),
        sa.Column("req_niche", sa.Text()),
        sa.Column("status", sa.String(length=32)),
        sa.Column("top10", sa.String(length=8)),
        sa.Column("applied_at", sa.Date()),
        sa.Column("reapply_not_before", sa.Date()),
        sa.Column("notes", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
        ),
    )
    op.create_index("ix_vacancies_status", "vacancies", ["user_id", "status"])
    op.create_index("ix_vacancies_top10", "vacancies", ["user_id", "top10", "fit_score"])

    # ---------------------------------------------------------------- applications
    op.create_table(
        "applications",
        sa.Column("user_id", sa.Integer(), primary_key=True),
        sa.Column("source", sa.String(length=16), primary_key=True),
        sa.Column("vacancy_id", sa.String(length=64), primary_key=True),
        sa.Column("resume_slot", sa.String(length=8), primary_key=True),
        sa.Column("applied_at", sa.Date(), primary_key=True),
        sa.Column("company", sa.Text()),
        sa.Column("title", sa.Text()),
        sa.Column("hypothesis", sa.Text()),
        sa.Column("customization", sa.Text()),
        sa.Column("status", sa.String(length=32)),
        sa.Column("notes", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
        ),
    )
    op.create_index("ix_applications_status", "applications", ["user_id", "status"])

    # ---------------------------------------------------------------- vacancies_research
    op.create_table(
        "vacancies_research",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False, server_default="hh"),
        sa.Column("date", sa.Date()),
        sa.Column("vacancy_id", sa.String(length=64)),
        sa.Column("resume_slot", sa.String(length=8)),
        sa.Column("company", sa.Text()),
        sa.Column("title", sa.Text()),
        sa.Column("req_common", sa.Text()),
        sa.Column("req_key", sa.Text()),
        sa.Column("req_niche", sa.Text()),
        sa.Column("salary", sa.Text()),
        sa.Column("work_format", sa.Text()),
        sa.Column("relevance", sa.String(length=16)),
        sa.Column("top10", sa.String(length=8)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    )
    op.create_index("ix_research_user", "vacancies_research", ["user_id", "date"])

    # ---------------------------------------------------------------- state
    op.create_table(
        "state",
        sa.Column("user_id", sa.Integer(), primary_key=True),
        sa.Column("resume_slot", sa.String(length=8), primary_key=True),
        sa.Column("vacancy_id", sa.String(length=64), primary_key=True),
        sa.Column("processed_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    )

    # ---------------------------------------------------------------- profile
    op.create_table(
        "profile",
        sa.Column("user_id", sa.Integer(), primary_key=True),
        sa.Column("excluded_companies", sa.JSON()),
        sa.Column("resume_hashes", sa.JSON()),
        sa.Column("raw_markdown", sa.Text()),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
        ),
    )

    # ---------------------------------------------------------------- resumes
    op.create_table(
        "resumes",
        sa.Column("user_id", sa.Integer(), primary_key=True),
        sa.Column("slot", sa.String(length=8), primary_key=True),
        sa.Column("role", sa.String(length=32)),
        sa.Column("resume_hash", sa.String(length=128)),
        sa.Column("keywords", sa.JSON()),
        sa.Column("title", sa.Text()),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
        ),
    )

    # ---------------------------------------------------------------- resumes_history
    op.create_table(
        "resumes_history",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("slot", sa.String(length=8)),
        sa.Column("cycle", sa.String(length=32)),
        sa.Column("changed", sa.Text()),
        sa.Column("hypothesis", sa.Text()),
        sa.Column("impact", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    )
    op.create_index(
        "ix_resumes_history_user", "resumes_history", ["user_id", "created_at"]
    )

    # ---------------------------------------------------------------- cycles
    op.create_table(
        "cycles",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.Date()),
        sa.Column("ended_at", sa.Date()),
        sa.Column("summary", sa.Text()),
        sa.Column("metrics", sa.JSON()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()")),
    )
    op.create_index("ix_cycles_user", "cycles", ["user_id", "started_at"])

    op.execute("UPDATE meta SET value = '0002' WHERE key = 'schema_version'")


def downgrade() -> None:
    for idx in (
        "ix_cycles_user",
        "ix_resumes_history_user",
        "ix_research_user",
        "ix_applications_status",
        "ix_vacancies_top10",
        "ix_vacancies_status",
    ):
        op.drop_index(idx, table_name=_table_for_index(idx))
    for table in (
        "cycles",
        "resumes_history",
        "resumes",
        "profile",
        "state",
        "vacancies_research",
        "applications",
        "vacancies",
    ):
        op.drop_table(table)
    op.execute("UPDATE meta SET value = '0001' WHERE key = 'schema_version'")


def _table_for_index(index_name: str) -> str:
    return {
        "ix_cycles_user": "cycles",
        "ix_resumes_history_user": "resumes_history",
        "ix_research_user": "vacancies_research",
        "ix_applications_status": "applications",
        "ix_vacancies_top10": "vacancies",
        "ix_vacancies_status": "vacancies",
    }[index_name]
