"""Read-only public showcase routes for Guest Preview Mode (zero LLM calls, zero DB writes)."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.schemas.diagnostic import DemoQuestionRequest, DemoQuestionResponse
from app.schemas.graph import GraphResponse
from app.schemas.workspace import PublicWorkspaceListResponse
from app.services.graph_builder import (
    WorkspaceNotFoundError,
    get_public_demo_question,
    get_public_workspace_graph,
    list_public_workspaces,
)

router = APIRouter(prefix="/api/public", tags=["public"])


@router.get("/workspaces", response_model=PublicWorkspaceListResponse)
async def read_public_workspaces(
    session: AsyncSession = Depends(get_db_session),
) -> PublicWorkspaceListResponse:
    """List workspaces explicitly marked public for guest preview."""
    return await list_public_workspaces(session=session)


@router.get("/workspaces/{workspace_id}/graph", response_model=GraphResponse)
async def read_public_workspace_graph(
    workspace_id: UUID,
    session: AsyncSession = Depends(get_db_session),
) -> GraphResponse:
    """Retrieve the concept DAG for a public workspace (404 for private workspaces)."""
    try:
        return await get_public_workspace_graph(
            session=session,
            workspace_id=workspace_id,
        )
    except WorkspaceNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc


@router.post("/workspaces/{workspace_id}/demo-question", response_model=DemoQuestionResponse)
async def read_public_demo_question(
    workspace_id: UUID,
    payload: DemoQuestionRequest,
    session: AsyncSession = Depends(get_db_session),
) -> DemoQuestionResponse:
    """Return a cached diagnostic question for a public workspace without calling any LLM."""
    try:
        return await get_public_demo_question(
            session=session,
            workspace_id=workspace_id,
            request=payload,
        )
    except WorkspaceNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
