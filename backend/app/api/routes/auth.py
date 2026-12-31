"""FastAPI routes for user registration, login, and session profile."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import delete, select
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
    LoginRequest,
    RegisterRequest,
    UserPublic,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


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
    existing = await session.execute(select(User).where(User.email == payload.email))
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        )

    user = User(
        email=payload.email,
        full_name=payload.full_name,
        hashed_password=hash_password(payload.password),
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
    result = await session.execute(select(User).where(User.email == payload.email))
    user = result.scalar_one_or_none()
    if user is None or not verify_password(payload.password, user.hashed_password):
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
    if not verify_password(payload.password, current_user.hashed_password):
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
