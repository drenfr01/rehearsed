"""Add custom Voice Design persona fields to agent_voice.

Revision ID: a3f9d1e48c2b
Revises: e9a4c7d21f03
Create Date: 2026-12-29 21:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a3f9d1e48c2b"
down_revision: str | Sequence[str] | None = "e9a4c7d21f03"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add Voice Design persona metadata columns and CHECK constraints to ``agent_voice``."""
    with op.batch_alter_table("agent_voice") as batch_op:
        batch_op.add_column(sa.Column("display_name", sa.String(length=120), nullable=True))
        batch_op.add_column(sa.Column("voice_type", sa.String(length=32), nullable=False, server_default="prebuilt"))
        batch_op.add_column(sa.Column("prompt", sa.String(length=1000), nullable=True))
        batch_op.add_column(sa.Column("base_voice", sa.String(length=128), nullable=True))
        batch_op.add_column(sa.Column("gender", sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column("pitch", sa.String(length=16), nullable=True))
        batch_op.add_column(sa.Column("accent", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("live_fallback_voice_name", sa.String(length=128), nullable=True))
        batch_op.create_check_constraint(
            "ck_agent_voice_voice_type",
            "voice_type IN ('prebuilt', 'prompted')",
        )
        batch_op.create_check_constraint(
            "ck_agent_voice_pitch",
            "pitch IS NULL OR pitch IN ('low', 'medium', 'high')",
        )


def downgrade() -> None:
    """Remove Voice Design persona columns and CHECK constraints from ``agent_voice``."""
    with op.batch_alter_table("agent_voice") as batch_op:
        batch_op.drop_constraint("ck_agent_voice_pitch", type_="check")
        batch_op.drop_constraint("ck_agent_voice_voice_type", type_="check")
        batch_op.drop_column("live_fallback_voice_name")
        batch_op.drop_column("accent")
        batch_op.drop_column("pitch")
        batch_op.drop_column("gender")
        batch_op.drop_column("base_voice")
        batch_op.drop_column("prompt")
        batch_op.drop_column("voice_type")
        batch_op.drop_column("display_name")
