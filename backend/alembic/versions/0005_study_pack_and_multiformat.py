"""Add study pack fields, source_chunks, concept_node_chunks, and multi-format question columns.

Revision ID: 0005_study_pack_multiformat
Revises: 0004_workspace_is_public
Create Date: 2026-12-28
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0005_study_pack_multiformat"
down_revision: Union[str, Sequence[str], None] = "0004_workspace_is_public"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

json_type = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    # Workspaces: SHA-256 content_hash, background ingest tracking, enabled_question_types
    op.add_column("workspaces", sa.Column("content_hash", sa.String(length=64), nullable=True))
    op.create_index("ix_workspaces_content_hash", "workspaces", ["content_hash"])
    op.add_column(
        "workspaces",
        sa.Column(
            "ingest_status",
            sa.String(length=32),
            nullable=False,
            server_default="completed",
        ),
    )
    op.add_column(
        "workspaces",
        sa.Column(
            "ingest_progress",
            sa.Integer(),
            nullable=False,
            server_default="100",
        ),
    )
    op.add_column("workspaces", sa.Column("ingest_stage", sa.String(length=128), nullable=True))
    op.add_column("workspaces", sa.Column("ingest_error", sa.Text(), nullable=True))
    op.add_column(
        "workspaces",
        sa.Column(
            "enabled_question_types",
            json_type,
            nullable=False,
            server_default='["mcq", "short_answer", "long_answer", "applied"]',
        ),
    )

    # Concept nodes: notes_markdown and pack_status
    op.add_column("concept_nodes", sa.Column("notes_markdown", sa.Text(), nullable=True))
    op.add_column(
        "concept_nodes",
        sa.Column(
            "pack_status",
            sa.String(length=32),
            nullable=False,
            server_default="queued",
        ),
    )

    # Diagnostic questions: required_keywords, model_answer, source_page_range, origin
    op.add_column(
        "diagnostic_questions",
        sa.Column(
            "required_keywords",
            json_type,
            nullable=False,
            server_default="[]",
        ),
    )
    op.add_column("diagnostic_questions", sa.Column("model_answer", sa.Text(), nullable=True))
    op.add_column(
        "diagnostic_questions",
        sa.Column("source_page_range", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "diagnostic_questions",
        sa.Column(
            "origin",
            sa.String(length=32),
            nullable=False,
            server_default="study_pack",
        ),
    )

    # Source chunks table
    op.create_table(
        "source_chunks",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "workspace_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("page_range", sa.String(length=64), nullable=False),
        sa.Column("content_text", sa.Text(), nullable=False),
        sa.Column("module_hint", sa.String(length=255), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint("workspace_id", "chunk_index", name="uq_source_chunks_workspace_index"),
    )
    op.create_index("ix_source_chunks_workspace_id", "source_chunks", ["workspace_id"])

    # Concept-node-to-source-chunk link table
    op.create_table(
        "concept_node_chunks",
        sa.Column(
            "concept_node_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("concept_nodes.id", ondelete="CASCADE"),
            primary_key=True,
            nullable=False,
        ),
        sa.Column(
            "source_chunk_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("source_chunks.id", ondelete="CASCADE"),
            primary_key=True,
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_table("concept_node_chunks")
    op.drop_index("ix_source_chunks_workspace_id", table_name="source_chunks")
    op.drop_table("source_chunks")

    op.drop_column("diagnostic_questions", "origin")
    op.drop_column("diagnostic_questions", "source_page_range")
    op.drop_column("diagnostic_questions", "model_answer")
    op.drop_column("diagnostic_questions", "required_keywords")

    op.drop_column("concept_nodes", "pack_status")
    op.drop_column("concept_nodes", "notes_markdown")

    op.drop_column("workspaces", "enabled_question_types")
    op.drop_column("workspaces", "ingest_error")
    op.drop_column("workspaces", "ingest_stage")
    op.drop_column("workspaces", "ingest_progress")
    op.drop_column("workspaces", "ingest_status")
    op.drop_index("ix_workspaces_content_hash", table_name="workspaces")
    op.drop_column("workspaces", "content_hash")
