"""WorkspaceSettings ORM model storing per-workspace BKT parameters."""

from typing import TYPE_CHECKING
import uuid

from sqlalchemy import CheckConstraint, Float, ForeignKey, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.workspace import Workspace


class WorkspaceSettings(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Normalized per-workspace Bayesian Knowledge Tracing and mastery configuration."""

    __tablename__ = "workspace_settings"
    __table_args__ = (
        CheckConstraint("p_init >= 0.0 AND p_init <= 1.0", name="ck_ws_settings_p_init"),
        CheckConstraint("p_transit >= 0.0 AND p_transit <= 1.0", name="ck_ws_settings_p_transit"),
        CheckConstraint("p_slip >= 0.0 AND p_slip < 1.0", name="ck_ws_settings_p_slip"),
        CheckConstraint("p_guess >= 0.0 AND p_guess < 1.0", name="ck_ws_settings_p_guess"),
        CheckConstraint(
            "mastery_threshold > 0.0 AND mastery_threshold <= 1.0",
            name="ck_ws_settings_mastery_threshold",
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    p_init: Mapped[float] = mapped_column(Float, nullable=False)
    p_transit: Mapped[float] = mapped_column(Float, nullable=False)
    p_slip: Mapped[float] = mapped_column(Float, nullable=False)
    p_guess: Mapped[float] = mapped_column(Float, nullable=False)
    mastery_threshold: Mapped[float] = mapped_column(Float, nullable=False)

    workspace: Mapped["Workspace"] = relationship(back_populates="bkt_settings_row")
