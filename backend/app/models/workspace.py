"""Workspace ORM model representing an uploaded syllabus and its BKT settings."""

from typing import TYPE_CHECKING, Any
import uuid

from sqlalchemy import JSON, Boolean, ForeignKey, Integer, String, Text, Uuid, false
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.answer_draft import AnswerDraft
    from app.models.concept_node import ConceptNode
    from app.models.diagnostic_question import DiagnosticQuestion
    from app.models.prerequisite_edge import PrerequisiteEdge
    from app.models.reference_paper_question import ReferencePaperQuestion
    from app.models.source_chunk import SourceChunk
    from app.models.user import User
    from app.models.user_mastery import UserMastery
    from app.models.workspace_settings import WorkspaceSettings


class Workspace(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Stores workspace metadata and configurable Knowledge Tracing settings."""

    __tablename__ = "workspaces"

    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    source_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    ingest_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="completed",
        server_default="completed",
    )
    ingest_progress: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=100,
        server_default="100",
    )
    ingest_stage: Mapped[str | None] = mapped_column(String(128), nullable=True)
    ingest_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_mode: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="notes",
        server_default="notes",
    )
    difficulty_level: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="auto",
        server_default="auto",
    )
    reference_filename: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
    )
    reference_style_summary: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )
    enabled_question_types: Mapped[list[str]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=False,
        default=lambda: ["mcq", "short_answer", "long_answer", "applied"],
    )
    is_public: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=false(),
        index=True,
    )
    settings: Mapped[dict[str, Any]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=False,
    )

    owner: Mapped["User | None"] = relationship(back_populates="workspaces")

    bkt_settings_row: Mapped["WorkspaceSettings | None"] = relationship(
        back_populates="workspace",
        cascade="all, delete-orphan",
        uselist=False,
    )
    concept_nodes: Mapped[list["ConceptNode"]] = relationship(
        back_populates="workspace",
        cascade="all, delete-orphan",
    )
    prerequisite_edges: Mapped[list["PrerequisiteEdge"]] = relationship(
        back_populates="workspace",
        cascade="all, delete-orphan",
    )
    mastery_records: Mapped[list["UserMastery"]] = relationship(
        back_populates="workspace",
        cascade="all, delete-orphan",
    )
    diagnostic_questions: Mapped[list["DiagnosticQuestion"]] = relationship(
        back_populates="workspace",
        cascade="all, delete-orphan",
    )
    source_chunks: Mapped[list["SourceChunk"]] = relationship(
        back_populates="workspace",
        cascade="all, delete-orphan",
    )
    reference_paper_questions: Mapped[list["ReferencePaperQuestion"]] = relationship(
        back_populates="workspace",
        cascade="all, delete-orphan",
    )
    answer_drafts: Mapped[list["AnswerDraft"]] = relationship(
        back_populates="workspace",
        cascade="all, delete-orphan",
    )
