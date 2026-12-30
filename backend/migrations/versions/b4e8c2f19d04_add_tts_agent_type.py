"""Allow tts agent_type in agent_llm_config check constraint.

Revision ID: b4e8c2f19d04
Revises: a3f9d1e48c2b
Create Date: 2026-12-29 21:30:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "b4e8c2f19d04"
down_revision: str | Sequence[str] | None = "a3f9d1e48c2b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_AGENT_TYPES = (
    "'student_agent', 'student_choice_agent', 'voice_ingress', 'inline_feedback', 'summary_feedback', 'gemini_live'"
)
_NEW_AGENT_TYPES = f"{_OLD_AGENT_TYPES}, 'tts'"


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
    """Extend ``ck_agent_llm_config_agent_type`` to permit ``tts``."""
    _replace_agent_type_check(_NEW_AGENT_TYPES)


def downgrade() -> None:
    """Remove ``tts`` rows and restore the six-role check constraint."""
    op.execute("DELETE FROM agent_llm_config WHERE agent_type = 'tts'")
    _replace_agent_type_check(_OLD_AGENT_TYPES)
