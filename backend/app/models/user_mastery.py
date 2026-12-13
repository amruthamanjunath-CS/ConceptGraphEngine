"""UserMastery ORM model tracking Bayesian Knowledge Tracing state per concept."""

from datetime import datetime
from typing import TYPE_CHECKING
import uuid

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.concept_node import ConceptNode
    from app.models.workspace import Workspace


class UserMastery(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Stores per-user Bayesian Knowledge Tracing probability for a concept node."""

    __tablename__ = "user_mastery"
    __table_args__ = (
        UniqueConstraint("workspace_id", "user_id", "node_id", name="uq_user_mastery_ws_user_node"),
        CheckConstraint("p_mastery >= 0.0 AND p_mastery <= 1.0", name="ck_user_mastery_prob_range"),
        CheckConstraint("attempts >= 0", name="ck_user_mastery_attempts_nonneg"),
        CheckConstraint("correct_attempts >= 0", name="ck_user_mastery_correct_nonneg"),
    )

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
    p_mastery: Mapped[float] = mapped_column(Float, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    correct_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_practiced_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    workspace: Mapped["Workspace"] = relationship(back_populates="mastery_records")
    node: Mapped["ConceptNode"] = relationship(back_populates="mastery_records")
