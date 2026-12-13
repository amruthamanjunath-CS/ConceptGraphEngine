"""Workspace ORM model representing an uploaded syllabus and its BKT settings."""

from typing import TYPE_CHECKING, Any

from sqlalchemy import JSON, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.concept_node import ConceptNode
    from app.models.diagnostic_question import DiagnosticQuestion
    from app.models.prerequisite_edge import PrerequisiteEdge
    from app.models.user_mastery import UserMastery
    from app.models.workspace_settings import WorkspaceSettings


class Workspace(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Stores workspace metadata and configurable Knowledge Tracing settings."""

    __tablename__ = "workspaces"

    title: Mapped[str] = mapped_column(String(255), nullable=False)
    source_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    settings: Mapped[dict[str, Any]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=False,
    )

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
