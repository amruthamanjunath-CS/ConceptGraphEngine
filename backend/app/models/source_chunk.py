"""SourceChunk ORM model and concept-to-chunk association table."""

from datetime import datetime
from typing import TYPE_CHECKING
import uuid

from sqlalchemy import (
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, UUIDPrimaryKeyMixin, utc_now

if TYPE_CHECKING:
    from app.models.concept_node import ConceptNode
    from app.models.workspace import Workspace


concept_node_chunks = Table(
    "concept_node_chunks",
    Base.metadata,
    Column(
        "concept_node_id",
        Uuid(as_uuid=True),
        ForeignKey("concept_nodes.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "source_chunk_id",
        Uuid(as_uuid=True),
        ForeignKey("source_chunks.id", ondelete="CASCADE"),
        primary_key=True,
    ),
)


class SourceChunk(UUIDPrimaryKeyMixin, Base):
    """Stores an extracted page-range chunk from an uploaded syllabus PDF."""

    __tablename__ = "source_chunks"
    __table_args__ = (
        UniqueConstraint("workspace_id", "chunk_index", name="uq_source_chunks_workspace_index"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    page_range: Mapped[str] = mapped_column(String(64), nullable=False)
    content_text: Mapped[str] = mapped_column(Text, nullable=False)
    module_hint: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        nullable=False,
    )

    workspace: Mapped["Workspace"] = relationship(back_populates="source_chunks")
    concept_nodes: Mapped[list["ConceptNode"]] = relationship(
        secondary=concept_node_chunks,
        back_populates="source_chunks",
    )
