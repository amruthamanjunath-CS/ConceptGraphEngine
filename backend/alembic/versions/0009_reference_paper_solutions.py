"""Create reference_paper_questions table for Past Paper Solutions.

Revision ID: 0009_reference_paper_solutions
Revises: 0008_workspace_reference_pyq
Create Date: 2026-12-31
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0009_reference_paper_solutions"
down_revision: Union[str, Sequence[str], None] = "0008_workspace_reference_pyq"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "reference_paper_questions",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("workspace_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("question_label", sa.String(length=64), nullable=False),
        sa.Column("marks", sa.String(length=32), nullable=True),
        sa.Column("question_text", sa.Text(), nullable=False),
        sa.Column("solution_markdown", sa.Text(), nullable=True),
        sa.Column(
            "status",
            sa.String(length=24),
            nullable=False,
            server_default="pending",
        ),
        sa.Column(
            "display_order",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_reference_paper_questions_workspace_id",
        "reference_paper_questions",
        ["workspace_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_reference_paper_questions_workspace_id",
        table_name="reference_paper_questions",
    )
    op.drop_table("reference_paper_questions")
