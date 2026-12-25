"""Privacy-аналитика: таблица analytics_events (self-hosted, без PII).

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-25

События — только event_type + path (без IP, cookie, user_id): приватность по
дизайну. Счётчик просмотров/CTA для лэндинга и онбординга.
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "analytics_events",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("path", sa.String(length=512), nullable=False, server_default=""),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index("ix_analytics_events_created_at", "analytics_events", ["created_at"])
    op.execute("UPDATE meta SET value = '0008' WHERE key = 'schema_version'")


def downgrade() -> None:
    op.drop_index("ix_analytics_events_created_at", table_name="analytics_events")
    op.drop_table("analytics_events")
    op.execute("UPDATE meta SET value = '0007' WHERE key = 'schema_version'")
