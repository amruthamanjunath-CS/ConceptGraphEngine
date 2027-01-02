"""FastAPI routes for adaptive diagnostic questioning and BKT answer submission."""

from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.deps import get_current_user
from app.api.routes.workspaces import get_llm_dependency
from app.core.config import Settings, get_settings
from app.core.database import get_db_session, get_session_factory
from app.core.llm import LLMError, LLMRateLimitError, LLMProvider, LLMTimeoutError
from app.models.user import User
from app.schemas.diagnostic import (
    AnswerDraftDeleteResponse,
    AnswerDraftResponse,
    AnswerDraftUpsertRequest,
    DiagnosticNextRequest,
    DiagnosticNextResponse,
    DiagnosticSubmitRequest,
    DiagnosticSubmitResponse,
)
from app.services.diagnostic import (
    AnswerDraftTooLongError,
    DiagnosticNodeNotFoundError,
    DiagnosticQuestionAlreadyAnsweredError,
    DiagnosticQuestionNotFoundError,
    DiagnosticQuestionOwnershipError,
    delete_answer_draft,
    generate_next_diagnostic,
    get_answer_draft,
    submit_diagnostic_answer,
    upsert_answer_draft,
)
from app.services.graph_builder import WorkspaceNotFoundError

router = APIRouter(prefix="/api/workspaces/{workspace_id}/diagnostic", tags=["diagnostic"])
draft_router = APIRouter(prefix="/api/diagnostic", tags=["diagnostic"])


def get_session_factory_dependency() -> async_sessionmaker[AsyncSession]:
    """FastAPI dependency returning the async session factory for background tasks."""
    return get_session_factory()


@router.post("/next", response_model=DiagnosticNextResponse)
async def next_diagnostic_question(
    workspace_id: UUID,
    payload: DiagnosticNextRequest,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory_dependency),
    settings: Settings = Depends(get_settings),
    llm_provider: LLMProvider = Depends(get_llm_dependency),
) -> DiagnosticNextResponse:
    """Select the next target or root-gap concept and return or generate a diagnostic question."""
    try:
        return await generate_next_diagnostic(
            session=session,
            llm_provider=llm_provider,
            settings=settings,
            workspace_id=workspace_id,
            user_id=str(current_user.id),
            request=payload,
            owner_id=current_user.id,
            background_tasks=background_tasks,
            session_factory=session_factory,
        )
    except (WorkspaceNotFoundError, DiagnosticNodeNotFoundError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except LLMRateLimitError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=str(exc),
        ) from exc
    except LLMTimeoutError as exc:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail=str(exc),
        ) from exc
    except LLMError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc


@router.post("/submit", response_model=DiagnosticSubmitResponse)
async def submit_diagnostic(
    workspace_id: UUID,
    payload: DiagnosticSubmitRequest,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory_dependency),
    settings: Settings = Depends(get_settings),
    llm_provider: LLMProvider = Depends(get_llm_dependency),
) -> DiagnosticSubmitResponse:
    """Grade immediately, update BKT mastery, and silently enqueue remediation on mistakes."""
    try:
        return await submit_diagnostic_answer(
            session=session,
            workspace_id=workspace_id,
            user_id=str(current_user.id),
            request=payload,
            owner_id=current_user.id,
            settings=settings,
            background_tasks=background_tasks,
            session_factory=session_factory,
            llm_provider=llm_provider,
        )
    except (
        WorkspaceNotFoundError,
        DiagnosticNodeNotFoundError,
        DiagnosticQuestionNotFoundError,
    ) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except DiagnosticQuestionOwnershipError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    except DiagnosticQuestionAlreadyAnsweredError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc


@draft_router.get("/questions/{question_id}/draft", response_model=AnswerDraftResponse)
async def load_question_draft(
    question_id: UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> AnswerDraftResponse:
    """Return the authenticated user's cloud-synced answer draft for a question."""
    try:
        return await get_answer_draft(
            session=session,
            question_id=question_id,
            user_id=current_user.id,
        )
    except DiagnosticQuestionNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except DiagnosticQuestionOwnershipError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc


@draft_router.put("/questions/{question_id}/draft", response_model=AnswerDraftResponse)
async def save_question_draft(
    question_id: UUID,
    payload: AnswerDraftUpsertRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
) -> AnswerDraftResponse:
    """Upsert the authenticated user's draft (or delete it if trimmed text is empty)."""
    try:
        return await upsert_answer_draft(
            session=session,
            question_id=question_id,
            user_id=current_user.id,
            draft_text=payload.draft_text,
            settings=settings,
        )
    except AnswerDraftTooLongError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    except DiagnosticQuestionNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except DiagnosticQuestionOwnershipError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc


@draft_router.delete(
    "/questions/{question_id}/draft",
    response_model=AnswerDraftDeleteResponse,
)
async def remove_question_draft(
    question_id: UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> AnswerDraftDeleteResponse:
    """Delete the authenticated user's saved answer draft for a question if present."""
    try:
        return await delete_answer_draft(
            session=session,
            question_id=question_id,
            user_id=current_user.id,
        )
    except DiagnosticQuestionNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except DiagnosticQuestionOwnershipError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
