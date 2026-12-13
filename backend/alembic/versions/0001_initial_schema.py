"""Initial Phase 1 schema for workspaces, concept_nodes, prerequisite_edges, and user_mastery.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-13
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial_schema"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "workspaces",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("source_filename", sa.String(length=255), nullable=False),
        sa.Column(
            "settings",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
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
    )

    op.create_table(
        "concept_nodes",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "workspace_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("concept_key", sa.String(length=128), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "metadata_json",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint("workspace_id", "concept_key", name="uq_concept_nodes_workspace_key"),
    )
    op.create_index("ix_concept_nodes_workspace_id", "concept_nodes", ["workspace_id"])

    op.create_table(
        "prerequisite_edges",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "workspace_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "source_node_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("concept_nodes.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "target_node_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("concept_nodes.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("weight", sa.Float(), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint(
            "workspace_id",
            "source_node_id",
            "target_node_id",
            name="uq_prerequisite_edges_workspace_src_tgt",
        ),
        sa.CheckConstraint("source_node_id != target_node_id", name="ck_prerequisite_no_self_loop"),
        sa.CheckConstraint("weight > 0.0 AND weight <= 1.0", name="ck_prerequisite_weight_range"),
    )
    op.create_index("ix_prerequisite_edges_workspace_id", "prerequisite_edges", ["workspace_id"])
    op.create_index("ix_prerequisite_edges_source_node_id", "prerequisite_edges", ["source_node_id"])
    op.create_index("ix_prerequisite_edges_target_node_id", "prerequisite_edges", ["target_node_id"])

    op.create_table(
        "user_mastery",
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
        sa.Column("p_mastery", sa.Float(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("correct_attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_practiced_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.UniqueConstraint("workspace_id", "user_id", "node_id", name="uq_user_mastery_ws_user_node"),
        sa.CheckConstraint("p_mastery >= 0.0 AND p_mastery <= 1.0", name="ck_user_mastery_prob_range"),
        sa.CheckConstraint("attempts >= 0", name="ck_user_mastery_attempts_nonneg"),
        sa.CheckConstraint("correct_attempts >= 0", name="ck_user_mastery_correct_nonneg"),
    )
    op.create_index("ix_user_mastery_workspace_id", "user_mastery", ["workspace_id"])
    op.create_index("ix_user_mastery_node_id", "user_mastery", ["node_id"])
    op.create_index("ix_user_mastery_user_id", "user_mastery", ["user_id"])


def downgrade() -> None:
    op.drop_table("user_mastery")
    op.drop_table("prerequisite_edges")
    op.drop_table("concept_nodes")
    op.drop_table("workspaces")
