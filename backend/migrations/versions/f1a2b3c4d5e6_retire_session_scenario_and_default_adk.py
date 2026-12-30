"""Retire session.scenario_id and default simulation_session.orchestrator_backend to adk.

Revision ID: f1a2b3c4d5e6
Revises: c4b8e2f19a01
Create Date: 2026-12-29 15:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f1a2b3c4d5e6"
down_revision: str | None = "c4b8e2f19a01"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Drop transitional session.scenario_id and default simulation runs to ADK."""
    with op.batch_alter_table("session") as batch_op:
        batch_op.drop_column("scenario_id")
    op.alter_column(
        "simulation_session",
        "orchestrator_backend",
        existing_type=sa.String(length=32),
        server_default="adk",
        existing_nullable=False,
    )


def downgrade() -> None:
    """Restore session.scenario_id and langgraph server_default on simulation_session."""
    op.alter_column(
        "simulation_session",
        "orchestrator_backend",
        existing_type=sa.String(length=32),
        server_default="langgraph",
        existing_nullable=False,
    )
    with op.batch_alter_table("session") as batch_op:
        batch_op.add_column(sa.Column("scenario_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key(
            "fk_session_scenario_id",
            "scenario",
            ["scenario_id"],
            ["id"],
            ondelete="SET NULL",
        )
