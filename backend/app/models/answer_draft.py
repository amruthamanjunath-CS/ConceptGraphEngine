"""AnswerDraft ORM model storing cloud-synced in-progress diagnostic answers."""

from datetime import datetime
from typing import TYPE_CHECKING
import uuid

from sqlalchemy import DateTime, ForeignKey, Text, UniqueConstraint, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, UUIDPrimaryKeyMixin, utc_now

if TYPE_CHECKING:
    from app.models.diagnostic_question import DiagnosticQuestion
    from app.models.user import User
    from app.models.workspace import Workspace


class AnswerDraft(UUIDPrimaryKeyMixin, Base):
    """Stores a user's cross-device in-progress draft answer for one diagnostic question."""

    __tablename__ = "answer_drafts"
    __table_args__ = (
        UniqueConstraint("user_id", "question_id", name="uq_answer_drafts_user_question"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    question_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("diagnostic_questions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    draft_text: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
        server_default=func.now(),
        nullable=False,
    )

    user: Mapped["User"] = relationship(back_populates="answer_drafts")
    workspace: Mapped["Workspace"] = relationship(back_populates="answer_drafts")
    question: Mapped["DiagnosticQuestion"] = relationship(back_populates="answer_drafts")
