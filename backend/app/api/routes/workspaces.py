"""FastAPI routes for syllabus ingestion, ingest-status polling, study packs, and concept graphs."""

import json
from uuid import UUID

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    Response,
    UploadFile,
    status,
)
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.deps import get_current_user
from app.core.config import Settings, get_settings
from app.core.database import get_db_session, get_session_factory
from app.core.llm import (
    LLMError,
    LLMRateLimitError,
    LLMProvider,
    LLMTimeoutError,
    get_cached_llm_provider,
    get_llm_provider,
)
from app.models.user import User
from app.schemas.diagnostic import (
    NodeGenerateFormatRequest,
    NodeGenerateFormatResponse,
    NodePrioritizeResponse,
    NodeRetryPackResponse,
    SUPPORTED_QUESTION_TYPES,
)
from app.schemas.graph import GraphResponse
from app.schemas.workspace import (
    WorkspaceBKTSettingsOverride,
    WorkspaceDeleteResponse,
    WorkspaceIngestResponse,
    WorkspaceIngestStatusResponse,
    WorkspaceListResponse,
    WorkspaceMasteryResponse,
    WorkspaceSettingsUpdateRequest,
    WorkspaceSettingsUpdateResponse,
)
from app.services.diagnostic import DiagnosticNodeNotFoundError
from app.services.graph_builder import (
    SyllabusExtractionError,
    WorkspaceNotFoundError,
    delete_workspace,
    get_workspace_graph,
    get_workspace_ingest_status,
    get_workspace_mastery,
    list_workspaces,
    prepare_async_ingest,
    run_async_ingest_pipeline,
    update_workspace_settings,
)
from app.services.study_pack import (
    EmptyGenerationError,
    build_single_concept_study_pack,
    generate_format_questions_for_node,
    prioritize_node_study_pack,
    retry_node_study_pack,
)

router = APIRouter(prefix="/api/workspaces", tags=["workspaces"])

PDF_MIME_TYPES = {"application/pdf", "application/x-pdf"}


def get_llm_dependency(settings: Settings = Depends(get_settings)) -> LLMProvider:
    """FastAPI dependency returning a cached LLMProvider for default settings."""
    if settings is get_settings():
        return get_cached_llm_provider()
    return get_llm_provider(settings)


def get_workspaces_session_factory() -> async_sessionmaker[AsyncSession]:
    """FastAPI dependency returning the async session factory for background ingestion tasks."""
    return get_session_factory()


def _parse_question_types_json(raw: str | None) -> list[str] | None:
    if raw is None or not raw.strip():
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Invalid question_types_json: {exc}",
        ) from exc
    if not isinstance(parsed, list) or not parsed:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="question_types_json must be a non-empty JSON array of question formats.",
        )
    valid = set(SUPPORTED_QUESTION_TYPES)
    cleaned: list[str] = []
    for item in parsed:
        if not isinstance(item, str):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="All items in question_types_json must be strings.",
            )
        norm = item.strip().lower()
        if norm not in valid:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Unsupported question format: {item}. Allowed: {sorted(valid)}.",
            )
        if norm not in cleaned:
            cleaned.append(norm)
    return cleaned


@router.post(
    "/ingest",
    response_model=WorkspaceIngestResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def ingest_workspace_syllabus(
    response: Response,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    settings_json: str | None = Form(default=None),
    question_types_json: str | None = Form(default=None),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_workspaces_session_factory),
    settings: Settings = Depends(get_settings),
    llm_provider: LLMProvider = Depends(get_llm_dependency),
) -> WorkspaceIngestResponse:
    """Zero-timeout syllabus ingest: SHA-256 dedup or save source_chunks & launch background worker (202)."""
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

    enabled_formats = _parse_question_types_json(question_types_json)
    pdf_bytes = await file.read()

    try:
        ingest_resp, needs_worker = await prepare_async_ingest(
            session=session,
            settings=settings,
            pdf_bytes=pdf_bytes,
            filename=filename,
            title_override=title,
            bkt_overrides=bkt_overrides,
            enabled_question_types=enabled_formats,
            owner_id=current_user.id,
        )
    except SyllabusExtractionError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc

    if not needs_worker:
        response.status_code = status.HTTP_200_OK
        return ingest_resp

    response.status_code = status.HTTP_202_ACCEPTED
    background_tasks.add_task(
        run_async_ingest_pipeline,
        session_factory=session_factory,
        llm_provider=llm_provider,
        settings=settings,
        workspace_id=ingest_resp.workspace_id,
        title_override=title,
    )
    return ingest_resp


@router.get("/{workspace_id}/ingest-status", response_model=WorkspaceIngestStatusResponse)
async def read_workspace_ingest_status(
    workspace_id: UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> WorkspaceIngestStatusResponse:
    """Poll background ingestion progress and per-node study pack readiness."""
    try:
        return await get_workspace_ingest_status(
            session=session,
            workspace_id=workspace_id,
            owner_id=current_user.id,
        )
    except WorkspaceNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc


@router.post("/{workspace_id}/nodes/{node_id}/prioritize", response_model=NodePrioritizeResponse)
async def prioritize_workspace_node(
    workspace_id: UUID,
    node_id: UUID,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_workspaces_session_factory),
    settings: Settings = Depends(get_settings),
    llm_provider: LLMProvider = Depends(get_llm_dependency),
) -> NodePrioritizeResponse:
    """Bump a queued concept node to the front of the background study pack queue."""
    try:
        result, schedule_single = await prioritize_node_study_pack(
            session=session,
            workspace_id=workspace_id,
            node_id=node_id,
            owner_id=current_user.id,
        )
    except (WorkspaceNotFoundError, DiagnosticNodeNotFoundError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc

    if schedule_single:
        background_tasks.add_task(
            build_single_concept_study_pack,
            session_factory=session_factory,
            llm_provider=llm_provider,
            settings=settings,
            workspace_id=workspace_id,
            node_id=node_id,
            requested_formats=None,
            origin="study_pack",
            overwrite_notes=True,
        )
    return result


@router.post("/{workspace_id}/nodes/{node_id}/retry-pack", response_model=NodeRetryPackResponse)
async def retry_workspace_node_pack(
    workspace_id: UUID,
    node_id: UUID,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_workspaces_session_factory),
    settings: Settings = Depends(get_settings),
    llm_provider: LLMProvider = Depends(get_llm_dependency),
) -> NodeRetryPackResponse:
    """Owner-only retry endpoint for failed (or stuck) concept study packs."""
    try:
        result, schedule_single = await retry_node_study_pack(
            session=session,
            workspace_id=workspace_id,
            node_id=node_id,
            owner_id=current_user.id,
        )
    except (WorkspaceNotFoundError, DiagnosticNodeNotFoundError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc

    if schedule_single:
        background_tasks.add_task(
            build_single_concept_study_pack,
            session_factory=session_factory,
            llm_provider=llm_provider,
            settings=settings,
            workspace_id=workspace_id,
            node_id=node_id,
            requested_formats=None,
            origin="study_pack",
            overwrite_notes=True,
        )
    return result


@router.post(
    "/{workspace_id}/nodes/{node_id}/generate-format",
    response_model=NodeGenerateFormatResponse,
)
async def generate_workspace_node_format(
    workspace_id: UUID,
    node_id: UUID,
    payload: NodeGenerateFormatRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_workspaces_session_factory),
    settings: Settings = Depends(get_settings),
    llm_provider: LLMProvider = Depends(get_llm_dependency),
) -> NodeGenerateFormatResponse:
    """On-demand generation of a question format for a concept using saved source_chunks."""
    try:
        return await generate_format_questions_for_node(
            session=session,
            session_factory=session_factory,
            llm_provider=llm_provider,
            settings=settings,
            workspace_id=workspace_id,
            node_id=node_id,
            question_type=payload.question_type,
            owner_id=current_user.id,
        )
    except (WorkspaceNotFoundError, DiagnosticNodeNotFoundError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except EmptyGenerationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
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


@router.get("", response_model=WorkspaceListResponse)
async def read_workspaces(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> WorkspaceListResponse:
    """List syllabus workspaces owned by the authenticated user."""
    return await list_workspaces(session=session, owner_id=current_user.id)


@router.get("/{workspace_id}/graph", response_model=GraphResponse)
async def read_workspace_graph(
    workspace_id: UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> GraphResponse:
    """Retrieve the persisted concept DAG and workspace settings for a workspace."""
    try:
        return await get_workspace_graph(
            session=session,
            workspace_id=workspace_id,
            owner_id=current_user.id,
        )
    except WorkspaceNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc


@router.get("/{workspace_id}/mastery", response_model=WorkspaceMasteryResponse)
async def read_workspace_mastery(
    workspace_id: UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> WorkspaceMasteryResponse:
    """Retrieve per-node BKT mastery state for the authenticated learner in a workspace."""
    try:
        return await get_workspace_mastery(
            session=session,
            workspace_id=workspace_id,
            user_id=str(current_user.id),
            owner_id=current_user.id,
        )
    except WorkspaceNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc


@router.patch("/{workspace_id}/settings", response_model=WorkspaceSettingsUpdateResponse)
async def patch_workspace_settings(
    workspace_id: UUID,
    payload: WorkspaceSettingsUpdateRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> WorkspaceSettingsUpdateResponse:
    """Update per-workspace BKT parameters, mastery threshold, and public preview visibility."""
    try:
        return await update_workspace_settings(
            session=session,
            workspace_id=workspace_id,
            overrides=payload,
            owner_id=current_user.id,
        )
    except WorkspaceNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc


@router.delete("/{workspace_id}", response_model=WorkspaceDeleteResponse)
async def remove_workspace(
    workspace_id: UUID,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> WorkspaceDeleteResponse:
    """Permanently delete a workspace owned by the authenticated user and all child data."""
    try:
        return await delete_workspace(
            session=session,
            workspace_id=workspace_id,
            owner_id=current_user.id,
        )
    except WorkspaceNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
