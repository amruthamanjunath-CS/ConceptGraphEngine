"""PrerequisiteEdge ORM model representing a directed dependency between concepts."""

from datetime import datetime
from typing import TYPE_CHECKING
import uuid

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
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


class PrerequisiteEdge(UUIDPrimaryKeyMixin, Base):
    """Directed edge: source_node_id is a prerequisite for target_node_id."""

    __tablename__ = "prerequisite_edges"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "source_node_id",
            "target_node_id",
            name="uq_prerequisite_edges_workspace_src_tgt",
        ),
        CheckConstraint("source_node_id != target_node_id", name="ck_prerequisite_no_self_loop"),
        CheckConstraint("weight > 0.0 AND weight <= 1.0", name="ck_prerequisite_weight_range"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source_node_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("concept_nodes.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    target_node_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("concept_nodes.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    weight: Mapped[float] = mapped_column(Float, nullable=False)
    rationale: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        nullable=False,
    )

    workspace: Mapped["Workspace"] = relationship(back_populates="prerequisite_edges")
    source_node: Mapped["ConceptNode"] = relationship(
        back_populates="outgoing_edges",
        foreign_keys=[source_node_id],
    )
    target_node: Mapped["ConceptNode"] = relationship(
        back_populates="incoming_edges",
        foreign_keys=[target_node_id],
    )
