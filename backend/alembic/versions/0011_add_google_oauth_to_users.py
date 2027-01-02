"""Make users.hashed_password nullable and add auth_provider column.

Revision ID: 0011_add_google_oauth_to_users
Revises: 0010_workspace_difficulty_level
Create Date: 2027-01-02
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0011_add_google_oauth_to_users"
down_revision: Union[str, Sequence[str], None] = "0010_workspace_difficulty_level"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column(
        "users",
        "hashed_password",
        existing_type=sa.String(length=255),
        nullable=True,
    )
    op.add_column(
        "users",
        sa.Column(
            "auth_provider",
            sa.String(length=32),
            nullable=False,
            server_default="local",
        ),
    )


def downgrade() -> None:
    op.drop_column("users", "auth_provider")
    op.alter_column(
        "users",
        "hashed_password",
        existing_type=sa.String(length=255),
        nullable=False,
    )
