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
    DiagnosticNextRequest,
    DiagnosticNextResponse,
    DiagnosticSubmitRequest,
    DiagnosticSubmitResponse,
)
from app.services.diagnostic import (
    DiagnosticNodeNotFoundError,
    DiagnosticQuestionAlreadyAnsweredError,
    DiagnosticQuestionNotFoundError,
    DiagnosticQuestionOwnershipError,
    generate_next_diagnostic,
    submit_diagnostic_answer,
)
from app.services.graph_builder import WorkspaceNotFoundError

router = APIRouter(prefix="/api/workspaces/{workspace_id}/diagnostic", tags=["diagnostic"])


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
