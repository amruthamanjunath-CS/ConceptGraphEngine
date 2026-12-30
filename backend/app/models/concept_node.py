"""ConceptNode ORM model representing a concept extracted from a syllabus."""

from datetime import datetime
from typing import TYPE_CHECKING, Any
import uuid

from sqlalchemy import JSON, DateTime, ForeignKey, String, Text, UniqueConstraint, Uuid, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, UUIDPrimaryKeyMixin, utc_now
from app.models.source_chunk import concept_node_chunks

if TYPE_CHECKING:
    from app.models.diagnostic_question import DiagnosticQuestion
    from app.models.prerequisite_edge import PrerequisiteEdge
    from app.models.source_chunk import SourceChunk
    from app.models.user_mastery import UserMastery
    from app.models.workspace import Workspace


class ConceptNode(UUIDPrimaryKeyMixin, Base):
    """Represents a single knowledge concept within a workspace DAG."""

    __tablename__ = "concept_nodes"
    __table_args__ = (
        UniqueConstraint("workspace_id", "concept_key", name="uq_concept_nodes_workspace_key"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    concept_key: Mapped[str] = mapped_column(String(128), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    notes_markdown: Mapped[str | None] = mapped_column(Text, nullable=True)
    pack_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="queued",
        server_default="queued",
    )
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=False,
        default=dict,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        nullable=False,
    )

    workspace: Mapped["Workspace"] = relationship(back_populates="concept_nodes")
    outgoing_edges: Mapped[list["PrerequisiteEdge"]] = relationship(
        back_populates="source_node",
        foreign_keys="PrerequisiteEdge.source_node_id",
        cascade="all, delete-orphan",
    )
    incoming_edges: Mapped[list["PrerequisiteEdge"]] = relationship(
        back_populates="target_node",
        foreign_keys="PrerequisiteEdge.target_node_id",
        cascade="all, delete-orphan",
    )
    mastery_records: Mapped[list["UserMastery"]] = relationship(
        back_populates="node",
        cascade="all, delete-orphan",
    )
    diagnostic_questions: Mapped[list["DiagnosticQuestion"]] = relationship(
        back_populates="node",
        cascade="all, delete-orphan",
    )
    source_chunks: Mapped[list["SourceChunk"]] = relationship(
        secondary=concept_node_chunks,
        back_populates="concept_nodes",
    )
