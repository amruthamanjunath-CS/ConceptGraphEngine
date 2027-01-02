"""FastAPI routes for user registration, login, Google OAuth, and session profile."""

import asyncio

from fastapi import APIRouter, Depends, HTTPException, status
from google.auth.exceptions import GoogleAuthError
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_user
from app.core.config import Settings, get_settings
from app.core.database import get_db_session
from app.core.security import create_access_token, hash_password, verify_password
from app.models.concept_node import ConceptNode
from app.models.diagnostic_question import DiagnosticQuestion
from app.models.user import User
from app.models.user_mastery import UserMastery
from app.models.workspace import Workspace
from app.schemas.auth import (
    AuthTokenResponse,
    DeleteAccountRequest,
    DeleteAccountResponse,
    GoogleAuthRequest,
    LoginRequest,
    RegisterRequest,
    UserPublic,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _normalize_email(raw_email: str) -> str:
    return raw_email.strip().lower()


@router.post(
    "/register",
    response_model=AuthTokenResponse,
    status_code=status.HTTP_201_CREATED,
)
async def register(
    payload: RegisterRequest,
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> AuthTokenResponse:
    """Create a new user account and return a signed bearer access token."""
    normalized_email = _normalize_email(payload.email)
    existing = await session.execute(
        select(User).where(func.lower(User.email) == normalized_email)
    )
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        )

    user = User(
        email=normalized_email,
        full_name=payload.full_name,
        hashed_password=hash_password(payload.password),
        auth_provider="local",
    )
    session.add(user)
    await session.commit()
    await session.refresh(user)

    token, expires_in = create_access_token(user.id, settings)
    return AuthTokenResponse(
        access_token=token,
        expires_in=expires_in,
        user=UserPublic.model_validate(user),
    )


@router.post("/login", response_model=AuthTokenResponse)
async def login(
    payload: LoginRequest,
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> AuthTokenResponse:
    """Authenticate an existing user with email and password and return a JWT."""
    normalized_email = _normalize_email(payload.email)
    result = await session.execute(
        select(User).where(func.lower(User.email) == normalized_email)
    )
    user = result.scalar_one_or_none()
    if (
        user is None
        or not user.hashed_password
        or not verify_password(payload.password, user.hashed_password)
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token, expires_in = create_access_token(user.id, settings)
    return AuthTokenResponse(
        access_token=token,
        expires_in=expires_in,
        user=UserPublic.model_validate(user),
    )


@router.post("/google", response_model=AuthTokenResponse)
async def google_login(
    payload: GoogleAuthRequest,
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> AuthTokenResponse:
    """Verify a Google Identity Services ID token and issue an app JWT access token."""
    if not settings.google_client_id:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google sign-in is not configured.",
        )

    try:
        idinfo = await asyncio.to_thread(
            id_token.verify_oauth2_token,
            payload.credential,
            google_requests.Request(),
            settings.google_client_id,
        )
    except (ValueError, GoogleAuthError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Google authentication token.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    if not isinstance(idinfo, dict):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Google authentication token.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if idinfo.get("email_verified") is not True:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Google account email must be verified.",
        )

    raw_email = idinfo.get("email")
    if not isinstance(raw_email, str) or not raw_email.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Google account did not provide an email address.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    normalized_email = _normalize_email(raw_email)
    result = await session.execute(
        select(User).where(func.lower(User.email) == normalized_email)
    )
    user = result.scalar_one_or_none()
    if user is None:
        raw_name = idinfo.get("name")
        full_name = (
            raw_name.strip()
            if isinstance(raw_name, str) and raw_name.strip()
            else normalized_email.split("@", 1)[0]
        )
        user = User(
            email=normalized_email,
            full_name=full_name[:255],
            hashed_password=None,
            auth_provider="google",
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)

    token, expires_in = create_access_token(user.id, settings)
    return AuthTokenResponse(
        access_token=token,
        expires_in=expires_in,
        user=UserPublic.model_validate(user),
    )


@router.get("/me", response_model=UserPublic)
async def read_current_user(
    current_user: User = Depends(get_current_user),
) -> UserPublic:
    """Return the authenticated user's profile."""
    return UserPublic.model_validate(current_user)


@router.delete("/me", response_model=DeleteAccountResponse)
async def delete_current_user(
    payload: DeleteAccountRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> DeleteAccountResponse:
    """Permanently delete the authenticated user and cascade-delete all owned workspaces."""
    if current_user.auth_provider == "google":
        confirm_email = _normalize_email(payload.confirm_email or "")
        if not confirm_email:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Please type your email address to confirm account deletion.",
            )
        if confirm_email != _normalize_email(current_user.email):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Email address does not match your account. Account was not deleted.",
            )
    else:
        if not payload.password:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Password is required to confirm account deletion.",
            )
        if not current_user.hashed_password or not verify_password(
            payload.password, current_user.hashed_password
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Incorrect password. Account was not deleted.",
            )

    from app.services.study_pack import cancel_workspace_pack_queue

    ws_stmt = (
        select(Workspace)
        .where(Workspace.owner_id == current_user.id)
        .options(
            selectinload(Workspace.bkt_settings_row),
            selectinload(Workspace.concept_nodes).selectinload(ConceptNode.source_chunks),
            selectinload(Workspace.prerequisite_edges),
            selectinload(Workspace.mastery_records),
            selectinload(Workspace.diagnostic_questions),
            selectinload(Workspace.source_chunks),
        )
    )
    owned_workspaces = (await session.execute(ws_stmt)).scalars().all()

    for ws in owned_workspaces:
        cancel_workspace_pack_queue(ws.id)
        for node in ws.concept_nodes:
            node.source_chunks.clear()
        await session.delete(ws)

    await session.flush()

    user_id_str = str(current_user.id)
    await session.execute(delete(UserMastery).where(UserMastery.user_id == user_id_str))
    await session.execute(
        delete(DiagnosticQuestion).where(DiagnosticQuestion.user_id == user_id_str)
    )

    await session.delete(current_user)
    await session.commit()

    return DeleteAccountResponse(
        deleted=True,
        deleted_workspace_count=len(owned_workspaces),
    )
