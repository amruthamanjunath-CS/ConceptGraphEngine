"""Add optional reference_filename and reference_style_summary columns to workspaces.

Revision ID: 0008_workspace_reference_pyq
Revises: 0007_workspace_source_mode
Create Date: 2026-12-31
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0008_workspace_reference_pyq"
down_revision: Union[str, Sequence[str], None] = "0007_workspace_source_mode"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "workspaces",
        sa.Column(
            "reference_filename",
            sa.String(length=255),
            nullable=True,
        ),
    )
    op.add_column(
        "workspaces",
        sa.Column(
            "reference_style_summary",
            sa.Text(),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("workspaces", "reference_style_summary")
    op.drop_column("workspaces", "reference_filename")
