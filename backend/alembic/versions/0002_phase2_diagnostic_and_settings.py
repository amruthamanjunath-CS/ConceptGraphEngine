"""Phase 2 schema: workspace_settings and diagnostic_questions tables.

Revision ID: 0002_phase2_diagnostic
Revises: 0001_initial_schema
Create Date: 2026-12-13
"""

from typing import Sequence, Union
import uuid

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from app.core.config import get_settings

revision: str = "0002_phase2_diagnostic"
down_revision: Union[str, Sequence[str], None] = "0001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "workspace_settings",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "workspace_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("p_init", sa.Float(), nullable=False),
        sa.Column("p_transit", sa.Float(), nullable=False),
        sa.Column("p_slip", sa.Float(), nullable=False),
        sa.Column("p_guess", sa.Float(), nullable=False),
        sa.Column("mastery_threshold", sa.Float(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint("p_init >= 0.0 AND p_init <= 1.0", name="ck_ws_settings_p_init"),
        sa.CheckConstraint("p_transit >= 0.0 AND p_transit <= 1.0", name="ck_ws_settings_p_transit"),
        sa.CheckConstraint("p_slip >= 0.0 AND p_slip < 1.0", name="ck_ws_settings_p_slip"),
        sa.CheckConstraint("p_guess >= 0.0 AND p_guess < 1.0", name="ck_ws_settings_p_guess"),
        sa.CheckConstraint(
            "mastery_threshold > 0.0 AND mastery_threshold <= 1.0",
            name="ck_ws_settings_mastery_threshold",
        ),
    )
    op.create_index("ix_workspace_settings_workspace_id", "workspace_settings", ["workspace_id"])

    # Backfill workspace_settings from existing workspaces.settings JSONB rows.
    conn = op.get_bind()
    app_settings = get_settings()
    rows = conn.execute(sa.text("SELECT id, settings, created_at, updated_at FROM workspaces")).fetchall()
    ws_settings_table = sa.table(
        "workspace_settings",
        sa.column("id", sa.Uuid(as_uuid=True)),
        sa.column("workspace_id", sa.Uuid(as_uuid=True)),
        sa.column("p_init", sa.Float()),
        sa.column("p_transit", sa.Float()),
        sa.column("p_slip", sa.Float()),
        sa.column("p_guess", sa.Float()),
        sa.column("mastery_threshold", sa.Float()),
        sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("updated_at", sa.DateTime(timezone=True)),
    )
    for row in rows:
        data = row._mapping["settings"] or {}
        conn.execute(
            ws_settings_table.insert().values(
                id=uuid.uuid4(),
                workspace_id=row._mapping["id"],
                p_init=float(data.get("p_init", app_settings.default_p_init)),
                p_transit=float(data.get("p_transit", app_settings.default_p_transit)),
                p_slip=float(data.get("p_slip", app_settings.default_p_slip)),
                p_guess=float(data.get("p_guess", app_settings.default_p_guess)),
                mastery_threshold=float(
                    data.get("mastery_threshold", app_settings.default_mastery_threshold)
                ),
                created_at=row._mapping["created_at"],
                updated_at=row._mapping["updated_at"],
            )
        )

    op.create_table(
        "diagnostic_questions",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "workspace_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "node_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("concept_nodes.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("user_id", sa.String(length=128), nullable=False),
        sa.Column("question_type", sa.String(length=32), nullable=False),
        sa.Column("question_text", sa.Text(), nullable=False),
        sa.Column(
            "options",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column("correct_answer", sa.Text(), nullable=False),
        sa.Column(
            "accepted_answers",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column("micro_explanation", sa.Text(), nullable=False),
        sa.Column("is_answered", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("answered_correctly", sa.Boolean(), nullable=True),
        sa.Column("submitted_answer", sa.Text(), nullable=True),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index("ix_diagnostic_questions_workspace_id", "diagnostic_questions", ["workspace_id"])
    op.create_index("ix_diagnostic_questions_node_id", "diagnostic_questions", ["node_id"])
    op.create_index("ix_diagnostic_questions_user_id", "diagnostic_questions", ["user_id"])


def downgrade() -> None:
    op.drop_table("diagnostic_questions")
    op.drop_table("workspace_settings")
