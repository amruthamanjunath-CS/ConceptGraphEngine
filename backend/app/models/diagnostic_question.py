"""DiagnosticQuestion ORM model persisting generated assessment checks."""

from datetime import datetime
from typing import TYPE_CHECKING
import uuid

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, String, Text, Uuid, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, UUIDPrimaryKeyMixin, utc_now

if TYPE_CHECKING:
    from app.models.answer_draft import AnswerDraft
    from app.models.concept_node import ConceptNode
    from app.models.workspace import Workspace


class DiagnosticQuestion(UUIDPrimaryKeyMixin, Base):
    """Stores an LLM-generated diagnostic question and ground-truth grading metadata."""

    __tablename__ = "diagnostic_questions"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    node_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("concept_nodes.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    question_type: Mapped[str] = mapped_column(String(32), nullable=False)
    question_text: Mapped[str] = mapped_column(Text, nullable=False)
    options: Mapped[list[str]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=False,
        default=list,
    )
    correct_answer: Mapped[str] = mapped_column(Text, nullable=False)
    accepted_answers: Mapped[list[str]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=False,
        default=list,
    )
    required_keywords: Mapped[list[str]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        nullable=False,
        default=list,
    )
    model_answer: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_page_range: Mapped[str | None] = mapped_column(String(64), nullable=True)
    origin: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="study_pack",
        server_default="study_pack",
    )
    micro_explanation: Mapped[str] = mapped_column(Text, nullable=False)
    is_answered: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    answered_correctly: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    submitted_answer: Mapped[str | None] = mapped_column(Text, nullable=True)
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        nullable=False,
    )

    workspace: Mapped["Workspace"] = relationship(back_populates="diagnostic_questions")
    node: Mapped["ConceptNode"] = relationship(back_populates="diagnostic_questions")
    answer_drafts: Mapped[list["AnswerDraft"]] = relationship(
        back_populates="question",
        cascade="all, delete-orphan",
    )
