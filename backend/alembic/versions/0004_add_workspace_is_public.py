"""Add is_public flag to workspaces for read-only guest preview mode.

Revision ID: 0004_workspace_is_public
Revises: 0003_users_and_owner
Create Date: 2026-12-28
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0004_workspace_is_public"
down_revision: Union[str, Sequence[str], None] = "0003_users_and_owner"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "workspaces",
        sa.Column(
            "is_public",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.create_index("ix_workspaces_is_public", "workspaces", ["is_public"])


def downgrade() -> None:
    op.drop_index("ix_workspaces_is_public", table_name="workspaces")
    op.drop_column("workspaces", "is_public")
