"""FastAPI routes for adaptive diagnostic questioning and BKT answer submission."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.routes.workspaces import get_llm_dependency
from app.core.config import Settings, get_settings
from app.core.database import get_db_session
from app.core.llm import LLMError, LLMRateLimitError, LLMProvider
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


@router.post("/next", response_model=DiagnosticNextResponse)
async def next_diagnostic_question(
    workspace_id: UUID,
    payload: DiagnosticNextRequest,
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
    llm_provider: LLMProvider = Depends(get_llm_dependency),
) -> DiagnosticNextResponse:
    """Select the next target or root-gap concept and generate a diagnostic question."""
    try:
        return await generate_next_diagnostic(
            session=session,
            llm_provider=llm_provider,
            settings=settings,
            workspace_id=workspace_id,
            request=payload,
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
    except LLMError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc


@router.post("/submit", response_model=DiagnosticSubmitResponse)
async def submit_diagnostic(
    workspace_id: UUID,
    payload: DiagnosticSubmitRequest,
    session: AsyncSession = Depends(get_db_session),
) -> DiagnosticSubmitResponse:
    """Grade an answer, update BKT mastery, and return the backward root-gap trace."""
    try:
        return await submit_diagnostic_answer(
            session=session,
            workspace_id=workspace_id,
            request=payload,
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
