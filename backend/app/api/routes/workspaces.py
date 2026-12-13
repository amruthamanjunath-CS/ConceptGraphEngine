"""FastAPI routes for workspace syllabus ingestion and concept graph retrieval."""

from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.database import get_db_session
from app.core.llm import LLMError, LLMRateLimitError, LLMProvider, get_llm_provider
from app.schemas.graph import GraphResponse
from app.schemas.workspace import WorkspaceBKTSettingsOverride, WorkspaceIngestResponse
from app.services.graph_builder import (
    SyllabusExtractionError,
    WorkspaceNotFoundError,
    get_workspace_graph,
    ingest_syllabus,
)

router = APIRouter(prefix="/api/workspaces", tags=["workspaces"])

PDF_MIME_TYPES = {"application/pdf", "application/x-pdf"}


def get_llm_dependency(settings: Settings = Depends(get_settings)) -> LLMProvider:
    """FastAPI dependency returning the configured LLMProvider."""
    return get_llm_provider(settings)


@router.post(
    "/ingest",
    response_model=WorkspaceIngestResponse,
    status_code=status.HTTP_201_CREATED,
)
async def ingest_workspace_syllabus(
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    settings_json: str | None = Form(default=None),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
    llm_provider: LLMProvider = Depends(get_llm_dependency),
) -> WorkspaceIngestResponse:
    """Ingest an uploaded PDF syllabus, construct a DAG, and persist it to PostgreSQL."""
    filename = file.filename or "syllabus.pdf"
    is_pdf_extension = filename.lower().endswith(".pdf")
    is_pdf_mime = (file.content_type or "").lower() in PDF_MIME_TYPES
    if not (is_pdf_extension or is_pdf_mime):
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Only PDF files are supported for syllabus ingestion.",
        )

    bkt_overrides: WorkspaceBKTSettingsOverride | None = None
    if settings_json is not None and settings_json.strip():
        try:
            bkt_overrides = WorkspaceBKTSettingsOverride.model_validate_json(settings_json)
        except ValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Invalid workspace settings JSON: {exc}",
            ) from exc

    pdf_bytes = await file.read()
    try:
        return await ingest_syllabus(
            session=session,
            llm_provider=llm_provider,
            settings=settings,
            pdf_bytes=pdf_bytes,
            filename=filename,
            title_override=title,
            bkt_overrides=bkt_overrides,
        )
    except SyllabusExtractionError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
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


@router.get("/{workspace_id}/graph", response_model=GraphResponse)
async def read_workspace_graph(
    workspace_id: UUID,
    session: AsyncSession = Depends(get_db_session),
) -> GraphResponse:
    """Retrieve the persisted concept DAG and workspace settings for a workspace."""
    try:
        return await get_workspace_graph(session=session, workspace_id=workspace_id)
    except WorkspaceNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
