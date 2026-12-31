"""Pydantic v2 schemas for user registration, login, and authenticated profile responses."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


class RegisterRequest(BaseModel):
    """Request payload for POST /api/auth/register."""

    email: EmailStr
    full_name: str = Field(min_length=1, max_length=255)
    password: str = Field(min_length=8, max_length=128)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: EmailStr) -> str:
        """Store and look up emails in trimmed lowercase form."""
        return str(value).strip().lower()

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

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: EmailStr) -> str:
        """Normalize login email to trimmed lowercase."""
        return str(value).strip().lower()


class UserPublic(BaseModel):
    """Public representation of an authenticated user (never exposes hashed_password)."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: str
    full_name: str
    created_at: datetime


class AuthTokenResponse(BaseModel):
    """Bearer token response returned on register and login."""

    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    user: UserPublic


class DeleteAccountRequest(BaseModel):
    """Request payload for DELETE /api/auth/me requiring current password confirmation."""

    password: str = Field(min_length=1, max_length=128)


class DeleteAccountResponse(BaseModel):
    """Response returned by DELETE /api/auth/me."""

    deleted: bool = True
    deleted_workspace_count: int = 0
