"""User ORM model for authenticated accounts."""

from typing import TYPE_CHECKING

from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.answer_draft import AnswerDraft
    from app.models.workspace import Workspace


class User(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Stores registered user accounts (local Argon2 password or OAuth provider)."""

    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False, index=True)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    hashed_password: Mapped[str | None] = mapped_column(String(255), nullable=True)
    auth_provider: Mapped[str] = mapped_column(
        String(32), nullable=False, default="local", server_default="local"
    )

    workspaces: Mapped[list["Workspace"]] = relationship(back_populates="owner")
    answer_drafts: Mapped[list["AnswerDraft"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
    )
