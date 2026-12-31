"""Change workspaces.owner_id FK from ON DELETE SET NULL to ON DELETE CASCADE.

Revision ID: 0006_cascade_user_workspaces
Revises: 0005_study_pack_multiformat
Create Date: 2026-12-30
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0006_cascade_user_workspaces"
down_revision: Union[str, Sequence[str], None] = "0005_study_pack_multiformat"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint("fk_workspaces_owner_id_users", "workspaces", type_="foreignkey")
    op.create_foreign_key(
        "fk_workspaces_owner_id_users",
        "workspaces",
        "users",
        ["owner_id"],
        ["id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    op.drop_constraint("fk_workspaces_owner_id_users", "workspaces", type_="foreignkey")
    op.create_foreign_key(
        "fk_workspaces_owner_id_users",
        "workspaces",
        "users",
        ["owner_id"],
        ["id"],
        ondelete="SET NULL",
    )
