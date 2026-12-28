"""add active_live_connection table for multi-instance Live WS leases and rate limits

Revision ID: e9a4c7d21f03
Revises: c4b8e2f19a01
Create Date: 2026-12-28 04:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
import sqlmodel
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e9a4c7d21f03"
down_revision: str | Sequence[str] | None = "c4b8e2f19a01"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create ``active_live_connection`` table and supporting indexes."""
    op.create_table(
        "active_live_connection",
        sa.Column("created_at", sqlmodel.sql.sqltypes.UTCDateTime(), nullable=False),
        sa.Column("id", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("run_id", sa.String(), nullable=True),
        sa.Column("resumption_handle", sa.String(length=512), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("disconnected_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["run_id"], ["simulation_session.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["user_id"], ["user.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_active_live_connection_user_id"), "active_live_connection", ["user_id"], unique=False)
    op.create_index(op.f("ix_active_live_connection_run_id"), "active_live_connection", ["run_id"], unique=False)
    op.create_index(
        op.f("ix_active_live_connection_expires_at"), "active_live_connection", ["expires_at"], unique=False
    )
    op.create_index(
        "ix_active_live_connection_user_created",
        "active_live_connection",
        ["user_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    """Drop ``active_live_connection`` table and indexes."""
    op.drop_index("ix_active_live_connection_user_created", table_name="active_live_connection")
    op.drop_index(op.f("ix_active_live_connection_expires_at"), table_name="active_live_connection")
    op.drop_index(op.f("ix_active_live_connection_run_id"), table_name="active_live_connection")
    op.drop_index(op.f("ix_active_live_connection_user_id"), table_name="active_live_connection")
    op.drop_table("active_live_connection")

