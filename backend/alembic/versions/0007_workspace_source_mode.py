"""Add source_mode column to workspaces ('notes' vs 'syllabus').

Revision ID: 0007_workspace_source_mode
Revises: 0006_cascade_user_workspaces
Create Date: 2026-12-31
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0007_workspace_source_mode"
down_revision: Union[str, Sequence[str], None] = "0006_cascade_user_workspaces"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "workspaces",
        sa.Column(
            "source_mode",
            sa.String(length=32),
            nullable=False,
            server_default="notes",
        ),
    )


def downgrade() -> None:
    op.drop_column("workspaces", "source_mode")
