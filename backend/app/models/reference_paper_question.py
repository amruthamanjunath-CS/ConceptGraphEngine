"""ReferencePaperQuestion ORM model storing extracted PYQ questions and cached solutions."""

from datetime import datetime
from typing import TYPE_CHECKING
import uuid

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, UUIDPrimaryKeyMixin, utc_now

if TYPE_CHECKING:
    from app.models.workspace import Workspace


class ReferencePaperQuestion(UUIDPrimaryKeyMixin, Base):
    """Stores an exact question extracted from an uploaded reference/PYQ PDF and its solution."""

    __tablename__ = "reference_paper_questions"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    question_label: Mapped[str] = mapped_column(String(64), nullable=False)
    marks: Mapped[str | None] = mapped_column(String(32), nullable=True)
    question_text: Mapped[str] = mapped_column(Text, nullable=False)
    solution_markdown: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="pending",
        server_default="pending",
    )
    display_order: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        nullable=False,
    )

    workspace: Mapped["Workspace"] = relationship(back_populates="reference_paper_questions")
