"""Add difficulty_level column to workspaces.

Revision ID: 0010_workspace_difficulty_level
Revises: 0009_reference_paper_solutions
Create Date: 2027-01-02
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0010_workspace_difficulty_level"
down_revision: Union[str, Sequence[str], None] = "0009_reference_paper_solutions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "workspaces",
        sa.Column(
            "difficulty_level",
            sa.String(length=24),
            nullable=False,
            server_default="auto",
        ),
    )


def downgrade() -> None:
    op.drop_column("workspaces", "difficulty_level")
