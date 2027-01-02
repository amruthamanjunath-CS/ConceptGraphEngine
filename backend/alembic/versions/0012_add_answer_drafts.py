"""Add answer_drafts table for cloud-synced cross-device diagnostic drafts.

Revision ID: 0012_add_answer_drafts
Revises: 0011_add_google_oauth_to_users
Create Date: 2027-01-02
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0012_add_answer_drafts"
down_revision: Union[str, Sequence[str], None] = "0011_add_google_oauth_to_users"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "answer_drafts",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "user_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "workspace_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "question_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("diagnostic_questions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("draft_text", sa.Text(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint("user_id", "question_id", name="uq_answer_drafts_user_question"),
    )
    op.create_index("ix_answer_drafts_user_id", "answer_drafts", ["user_id"])
    op.create_index("ix_answer_drafts_workspace_id", "answer_drafts", ["workspace_id"])
    op.create_index("ix_answer_drafts_question_id", "answer_drafts", ["question_id"])


def downgrade() -> None:
    op.drop_index("ix_answer_drafts_question_id", table_name="answer_drafts")
    op.drop_index("ix_answer_drafts_workspace_id", table_name="answer_drafts")
    op.drop_index("ix_answer_drafts_user_id", table_name="answer_drafts")
    op.drop_table("answer_drafts")
