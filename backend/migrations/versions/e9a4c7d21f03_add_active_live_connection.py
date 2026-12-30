"""Add active_live_connection table and gemini_live agent_type check constraint.

Revision ID: e9a4c7d21f03
Revises: f1a2b3c4d5e6
Create Date: 2026-12-28 04:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
import sqlmodel
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e9a4c7d21f03"
down_revision: str | Sequence[str] | None = "f1a2b3c4d5e6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_PREV_AGENT_TYPES = "'student_agent', 'student_choice_agent', 'voice_ingress', 'inline_feedback', 'summary_feedback'"
_NEXT_AGENT_TYPES = f"{_PREV_AGENT_TYPES}, 'gemini_live'"


def _replace_agent_type_check(values_sql: str) -> None:
    """Replace ``ck_agent_llm_config_agent_type`` safely across Postgres and SQLite."""
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.drop_constraint("ck_agent_llm_config_agent_type", "agent_llm_config", type_="check")
        op.create_check_constraint(
            "ck_agent_llm_config_agent_type",
            "agent_llm_config",
            f"agent_type IN ({values_sql})",
        )
        return
    with op.batch_alter_table("agent_llm_config") as batch_op:
        batch_op.drop_constraint("ck_agent_llm_config_agent_type", type_="check")
        batch_op.create_check_constraint(
            "ck_agent_llm_config_agent_type",
            f"agent_type IN ({values_sql})",
        )


def upgrade() -> None:
    """Create ``active_live_connection`` table and extend ``agent_llm_config.agent_type`` for ``gemini_live``."""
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
    _replace_agent_type_check(_NEXT_AGENT_TYPES)


def downgrade() -> None:
    """Drop ``active_live_connection`` table and revert ``agent_llm_config.agent_type`` check constraint."""
    op.execute("DELETE FROM agent_llm_config WHERE agent_type = 'gemini_live'")
    _replace_agent_type_check(_PREV_AGENT_TYPES)
    op.drop_index("ix_active_live_connection_user_created", table_name="active_live_connection")
    op.drop_index(op.f("ix_active_live_connection_expires_at"), table_name="active_live_connection")
    op.drop_index(op.f("ix_active_live_connection_run_id"), table_name="active_live_connection")
    op.drop_index(op.f("ix_active_live_connection_user_id"), table_name="active_live_connection")
    op.drop_table("active_live_connection")

