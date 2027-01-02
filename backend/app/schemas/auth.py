"""Pydantic v2 schemas for user registration, login, and authenticated profile responses."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


class RegisterRequest(BaseModel):
    """Request payload for POST /api/auth/register."""

    email: EmailStr
    full_name: str = Field(min_length=1, max_length=255)
    password: str = Field(min_length=8, max_length=128)

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value: Any) -> Any:
        """Trim and lowercase emails before validation so mobile auto-capitalization works."""
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("full_name")
    @classmethod
    def clean_full_name(cls, value: str) -> str:
        """Ensure full_name is not blank whitespace."""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("full_name must not be blank.")
        return cleaned


class LoginRequest(BaseModel):
    """Request payload for POST /api/auth/login."""

    email: EmailStr
    password: str = Field(min_length=1, max_length=128)

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value: Any) -> Any:
        """Trim and lowercase login emails before validation."""
        if isinstance(value, str):
            return value.strip().lower()
        return value


class GoogleAuthRequest(BaseModel):
    """Request payload for POST /api/auth/google containing a Google ID token."""

    credential: str = Field(min_length=1)

    @field_validator("credential")
    @classmethod
    def strip_credential(cls, value: str) -> str:
        """Reject whitespace-only Google ID tokens."""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Google credential must not be blank.")
        return cleaned


class UserPublic(BaseModel):
    """Public representation of an authenticated user (never exposes hashed_password)."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: str
    full_name: str
    auth_provider: str = "local"
    created_at: datetime


class AuthTokenResponse(BaseModel):
    """Bearer token response returned on register, login, and Google OAuth."""

    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    user: UserPublic


class DeleteAccountRequest(BaseModel):
    """Request payload for DELETE /api/auth/me (password for local, confirm_email for Google)."""

    password: str | None = Field(default=None, max_length=128)
    confirm_email: str | None = Field(default=None, max_length=320)


class DeleteAccountResponse(BaseModel):
    """Response returned by DELETE /api/auth/me."""

    deleted: bool = True
    deleted_workspace_count: int = 0
