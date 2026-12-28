"""convert timestamps to timestamptz

Revision ID: d7519b05b6c8
Revises: b2b6536faafe
Create Date: 2026-12-27 19:19:48.416719
"""
from collections.abc import Sequence

import sqlmodel
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "d7519b05b6c8"
down_revision: str | Sequence[str] | None = "b2b6536faafe"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TIMESTAMP_COLUMNS: tuple[tuple[str, str], ...] = (
    ("agent", "created_at"),
    ("agent_llm_config", "created_at"),
    ("agent_llm_config", "updated_at"),
    ("agent_personality", "created_at"),
    ("agent_voice", "created_at"),
    ("avatar", "created_at"),
    ("feedback", "created_at"),
    ("llm_model", "created_at"),
    ("scenario", "created_at"),
    ("session", "created_at"),
    ("thread", "created_at"),
    ("user", "created_at"),
)


def upgrade() -> None:
    """Convert naive TIMESTAMP columns to UTC-aware TIMESTAMPTZ."""
    for table, column in TIMESTAMP_COLUMNS:
        op.alter_column(
            table,
            column,
            existing_type=postgresql.TIMESTAMP(),
            type_=sqlmodel.sql.sqltypes.UTCDateTime(),
            existing_nullable=False,
            postgresql_using=f"{column} AT TIME ZONE 'UTC'",
        )


def downgrade() -> None:
    """Revert UTC-aware TIMESTAMPTZ columns back to naive UTC TIMESTAMP."""
    for table, column in reversed(TIMESTAMP_COLUMNS):
        op.alter_column(
            table,
            column,
            existing_type=sqlmodel.sql.sqltypes.UTCDateTime(),
            type_=postgresql.TIMESTAMP(),
            existing_nullable=False,
            postgresql_using=f"{column} AT TIME ZONE 'UTC'",
        )
