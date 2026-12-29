"""add simulation_session, adk schema, whiteboard/feedback columns, and thinking_level

Revision ID: c4b8e2f19a01
Revises: d7519b05b6c8
Create Date: 2026-12-28 02:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
import sqlmodel
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "c4b8e2f19a01"
down_revision: str | Sequence[str] | None = "d7519b05b6c8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_AGENT_TYPES = (
    "'student_agent', 'student_choice_agent', 'voice_ingress', 'inline_feedback', 'summary_feedback'"
)
_THINKING_LEVELS = "'minimal', 'low', 'medium', 'high', 'xhigh'"


def _json_type() -> sa.types.TypeEngine:
    return postgresql.JSONB(astext_type=sa.Text()).with_variant(sa.JSON(), "sqlite")


def _create_simulation_session_table() -> None:
    op.create_table(
        "simulation_session",
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("scenario_id", sa.Integer(), nullable=True),
        sa.Column("mode", sa.String(length=32), server_default="classroom", nullable=False),
        sa.Column("scenario_snapshot", _json_type(), nullable=False),
        sa.Column("orchestrator_backend", sa.String(length=32), server_default="langgraph", nullable=False),
        sa.Column("research_subject_id", sa.String(length=64), nullable=False),
        sa.Column("app_version", sa.String(length=64), nullable=False),
        sa.Column("prompt_template_version", sa.String(length=64), nullable=False),
        sa.Column("resolved_llm_config", _json_type(), nullable=False),
        sa.CheckConstraint("mode IN ('classroom', 'one_on_one')", name="ck_simulation_session_mode"),
        sa.CheckConstraint("orchestrator_backend IN ('langgraph', 'adk')", name="ck_simulation_session_backend"),
        sa.ForeignKeyConstraint(["scenario_id"], ["scenario.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["user_id"], ["user.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_simulation_session_user_id"), "simulation_session", ["user_id"], unique=False)
    op.create_index(op.f("ix_simulation_session_scenario_id"), "simulation_session", ["scenario_id"], unique=False)
    op.create_index(
        op.f("ix_simulation_session_research_subject_id"),
        "simulation_session",
        ["research_subject_id"],
        unique=False,
    )


def _create_turn_idempotency_table() -> None:
    op.create_table(
        "turn_idempotency",
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("session_id", sa.String(), nullable=False),
        sa.Column("turn_id", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), server_default="in_progress", nullable=False),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("response_payload", _json_type(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('in_progress', 'completed', 'failed', 'blocked')",
            name="ck_turn_idempotency_status",
        ),
        sa.ForeignKeyConstraint(["session_id"], ["simulation_session.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("session_id", "turn_id", name="uq_turn_idempotency_session_turn"),
    )
    op.create_index(op.f("ix_turn_idempotency_session_id"), "turn_idempotency", ["session_id"], unique=False)


def _create_inline_feedback_table() -> None:
    op.create_table(
        "inline_feedback",
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("session_id", sa.String(), nullable=False),
        sa.Column("turn_id", sa.String(length=64), nullable=False),
        sa.Column("feedback_items", _json_type(), nullable=False),
        sa.Column("status", sa.String(length=32), server_default="ready", nullable=False),
        sa.CheckConstraint("status IN ('ready', 'failed')", name="ck_inline_feedback_status"),
        sa.ForeignKeyConstraint(["session_id"], ["simulation_session.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("session_id", "turn_id", name="uq_inline_feedback_session_turn"),
    )
    op.create_index(op.f("ix_inline_feedback_session_id"), "inline_feedback", ["session_id"], unique=False)


def _create_whiteboard_tables() -> None:
    op.create_table(
        "whiteboard_state",
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("session_id", sa.String(), nullable=False),
        sa.Column("board_version", sa.Integer(), server_default="0", nullable=False),
        sa.Column("elements", _json_type(), nullable=False),
        sa.Column("freehand_strokes", _json_type(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["session_id"], ["simulation_session.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("session_id"),
    )

    op.create_table(
        "whiteboard_history",
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("session_id", sa.String(), nullable=False),
        sa.Column("turn_id", sa.String(length=64), nullable=False),
        sa.Column("board_version", sa.Integer(), nullable=False),
        sa.Column("actor", sa.String(length=32), nullable=False),
        sa.Column("ops", _json_type(), nullable=False),
        sa.Column("artifact_key", sa.String(length=512), nullable=True),
        sa.CheckConstraint("actor IN ('teacher', 'student', 'system')", name="ck_whiteboard_history_actor"),
        sa.ForeignKeyConstraint(["session_id"], ["simulation_session.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_whiteboard_history_session_id"), "whiteboard_history", ["session_id"], unique=False)


def upgrade() -> None:
    """Create adk schema, simulation/whiteboard tables, scenario flags, and thinking_level."""
    bind = op.get_bind()
    is_postgres = bind.dialect.name == "postgresql"

    if is_postgres:
        op.execute("CREATE SCHEMA IF NOT EXISTS adk")

    _create_simulation_session_table()
    _create_turn_idempotency_table()
    _create_inline_feedback_table()
    _create_whiteboard_tables()

    op.add_column(
        "scenario",
        sa.Column("whiteboard_enabled", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.add_column(
        "scenario",
        sa.Column("in_the_moment_feedback_enabled", sa.Boolean(), server_default=sa.true(), nullable=False),
    )
    op.add_column("scenario", sa.Column("initial_whiteboard_state", _json_type(), nullable=True))
    op.add_column(
        "scenario",
        sa.Column("representation_rules", sa.Text(), server_default="", nullable=False),
    )

    op.add_column("session", sa.Column("scenario_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "fk_session_scenario_id",
        "session",
        "scenario",
        ["scenario_id"],
        ["id"],
        ondelete="SET NULL",
    )

    if is_postgres:
        op.alter_column(
            "agent_llm_config",
            "agent_type",
            existing_type=sa.Enum(
                "STUDENT_AGENT",
                "STUDENT_CHOICE_AGENT",
                "INLINE_FEEDBACK",
                "SUMMARY_FEEDBACK",
                name="agenttype",
            ),
            type_=sa.String(length=64),
            existing_nullable=False,
            postgresql_using="LOWER(agent_type::text)",
        )
        sa.Enum(name="agenttype").drop(bind, checkfirst=True)

    op.add_column(
        "agent_llm_config",
        sa.Column("thinking_level", sa.String(length=16), server_default="low", nullable=False),
    )
    op.create_check_constraint(
        "ck_agent_llm_config_agent_type",
        "agent_llm_config",
        f"agent_type IN ({_AGENT_TYPES})",
    )
    op.create_check_constraint(
        "ck_agent_llm_config_thinking_level",
        "agent_llm_config",
        f"thinking_level IN ({_THINKING_LEVELS})",
    )


def downgrade() -> None:
    """Revert simulation/whiteboard tables, scenario flags, thinking_level, and adk schema."""
    bind = op.get_bind()
    is_postgres = bind.dialect.name == "postgresql"

    op.drop_constraint("ck_agent_llm_config_thinking_level", "agent_llm_config", type_="check")
    op.drop_constraint("ck_agent_llm_config_agent_type", "agent_llm_config", type_="check")
    op.drop_column("agent_llm_config", "thinking_level")

    if is_postgres:
        op.execute("DELETE FROM agent_llm_config WHERE agent_type = 'voice_ingress'")
        agenttype_enum = sa.Enum(
            "STUDENT_AGENT",
            "STUDENT_CHOICE_AGENT",
            "INLINE_FEEDBACK",
            "SUMMARY_FEEDBACK",
            name="agenttype",
        )
        agenttype_enum.create(bind, checkfirst=True)
        op.alter_column(
            "agent_llm_config",
            "agent_type",
            existing_type=sa.String(length=64),
            type_=agenttype_enum,
            existing_nullable=False,
            postgresql_using="UPPER(agent_type)::agenttype",
        )

    op.drop_constraint("fk_session_scenario_id", "session", type_="foreignkey")
    op.drop_column("session", "scenario_id")

    op.drop_column("scenario", "representation_rules")
    op.drop_column("scenario", "initial_whiteboard_state")
    op.drop_column("scenario", "in_the_moment_feedback_enabled")
    op.drop_column("scenario", "whiteboard_enabled")

    op.drop_index(op.f("ix_whiteboard_history_session_id"), table_name="whiteboard_history")
    op.drop_table("whiteboard_history")
    op.drop_table("whiteboard_state")
    op.drop_index(op.f("ix_inline_feedback_session_id"), table_name="inline_feedback")
    op.drop_table("inline_feedback")
    op.drop_index(op.f("ix_turn_idempotency_session_id"), table_name="turn_idempotency")
    op.drop_table("turn_idempotency")
    op.drop_index(op.f("ix_simulation_session_research_subject_id"), table_name="simulation_session")
    op.drop_index(op.f("ix_simulation_session_scenario_id"), table_name="simulation_session")
    op.drop_index(op.f("ix_simulation_session_user_id"), table_name="simulation_session")
    op.drop_table("simulation_session")

    if is_postgres:
        op.execute("DROP SCHEMA IF EXISTS adk CASCADE")
