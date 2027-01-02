"""Pydantic v2 schemas for workspace configuration and ingestion responses."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.core.config import Settings

WorkspaceSourceMode = Literal["notes", "syllabus"]
WorkspaceDifficultyLevel = Literal["auto", "basic", "standard", "advanced"]
SUPPORTED_DIFFICULTY_LEVELS: tuple[WorkspaceDifficultyLevel, ...] = (
    "auto",
    "basic",
    "standard",
    "advanced",
)


class ReferencePaperStylePayload(BaseModel):
    """Structured LLM output distilling exam style from an optional reference/PYQ paper."""

    exam_style_overview: str = Field(min_length=1)
    phrasing_patterns: list[str] = Field(default_factory=list)
    mark_distribution: str = Field(default="")
    difficulty_level: str = Field(default="")
    question_balance: str = Field(default="")
    emphasized_topics: list[str] = Field(default_factory=list)
    distilled_summary: str = Field(min_length=1)


class WorkspaceBKTSettings(BaseModel):
    """Configurable per-workspace Bayesian Knowledge Tracing and mastery thresholds."""

    p_init: float = Field(ge=0.0, le=1.0)
    p_transit: float = Field(ge=0.0, le=1.0)
    p_slip: float = Field(ge=0.0, lt=1.0)
    p_guess: float = Field(ge=0.0, lt=1.0)
    mastery_threshold: float = Field(gt=0.0, le=1.0)

    @classmethod
    def from_app_settings(cls, settings: Settings) -> "WorkspaceBKTSettings":
        """Construct default workspace BKT settings from application Settings."""
        return cls(
            p_init=settings.default_p_init,
            p_transit=settings.default_p_transit,
            p_slip=settings.default_p_slip,
            p_guess=settings.default_p_guess,
            mastery_threshold=settings.default_mastery_threshold,
        )


class WorkspaceBKTSettingsOverride(BaseModel):
    """Optional partial override for workspace BKT settings supplied at ingest time."""

    p_init: float | None = Field(default=None, ge=0.0, le=1.0)
    p_transit: float | None = Field(default=None, ge=0.0, le=1.0)
    p_slip: float | None = Field(default=None, ge=0.0, lt=1.0)
    p_guess: float | None = Field(default=None, ge=0.0, lt=1.0)
    mastery_threshold: float | None = Field(default=None, gt=0.0, le=1.0)

    def resolve(self, settings: Settings) -> WorkspaceBKTSettings:
        """Merge partial overrides onto configured application defaults."""
        defaults = WorkspaceBKTSettings.from_app_settings(settings)
        updates = self.model_dump(exclude_none=True)
        return defaults.model_copy(update=updates)


class WorkspaceSettingsUpdateRequest(WorkspaceBKTSettingsOverride):
    """Partial update payload for PATCH /api/workspaces/{id}/settings."""

    is_public: bool | None = None
    difficulty_level: WorkspaceDifficultyLevel | None = None


class RemovedEdgeInfo(BaseModel):
    """Audit record describing an edge dropped during DAG enforcement."""

    source_key: str
    target_key: str
    weight: float
    reason: str


class WorkspaceIngestResponse(BaseModel):
    """Response returned after ingesting a syllabus PDF into a DAG workspace."""

    model_config = ConfigDict(from_attributes=True)

    workspace_id: UUID
    title: str
    source_filename: str
    is_public: bool = False
    content_hash: str | None = None
    reused_existing: bool = False
    ingest_status: str = "completed"
    ingest_progress: int = 100
    ingest_stage: str | None = None
    source_mode: WorkspaceSourceMode = "notes"
    difficulty_level: WorkspaceDifficultyLevel = "auto"
    reference_filename: str | None = None
    reference_style_summary: str | None = None
    enabled_question_types: list[str] = Field(default_factory=list)
    node_count: int = 0
    edge_count: int = 0
    chunk_count: int = 0
    dropped_edges: list[RemovedEdgeInfo] = Field(default_factory=list)
    settings: WorkspaceBKTSettings
    created_at: datetime


class NodePackStatusRead(BaseModel):
    """Compact per-node study pack build status for ingest-status polling."""

    node_id: UUID
    concept_key: str
    pack_status: str
    pack_error: str | None = None
    question_counts_by_type: dict[str, int] = Field(default_factory=dict)
    total_questions: int = 0


class WorkspaceIngestStatusResponse(BaseModel):
    """Response returned by GET /api/workspaces/{id}/ingest-status."""

    workspace_id: UUID
    title: str
    ingest_status: str
    ingest_progress: int
    ingest_stage: str | None = None
    ingest_error: str | None = None
    source_mode: WorkspaceSourceMode = "notes"
    difficulty_level: WorkspaceDifficultyLevel = "auto"
    reference_filename: str | None = None
    reference_style_summary: str | None = None
    enabled_question_types: list[str] = Field(default_factory=list)
    node_count: int = 0
    edge_count: int = 0
    ready_node_count: int = 0
    building_node_count: int = 0
    queued_node_count: int = 0
    failed_node_count: int = 0
    total_question_count: int = 0
    nodes: list[NodePackStatusRead] = Field(default_factory=list)


class WorkspaceSummary(BaseModel):
    """Summary metadata for a persisted workspace returned by list endpoints."""

    workspace_id: UUID
    title: str
    source_filename: str
    is_public: bool = False
    ingest_status: str = "completed"
    ingest_progress: int = 100
    source_mode: WorkspaceSourceMode = "notes"
    difficulty_level: WorkspaceDifficultyLevel = "auto"
    reference_filename: str | None = None
    reference_style_summary: str | None = None
    enabled_question_types: list[str] = Field(default_factory=list)
    node_count: int
    edge_count: int
    settings: WorkspaceBKTSettings
    created_at: datetime
    updated_at: datetime


class WorkspaceListResponse(BaseModel):
    """Response returned by GET /api/workspaces."""

    workspaces: list[WorkspaceSummary] = Field(default_factory=list)


class PublicWorkspaceSummary(BaseModel):
    """Safe, read-only summary for a public showcase workspace."""

    workspace_id: UUID
    title: str
    source_mode: WorkspaceSourceMode = "notes"
    difficulty_level: WorkspaceDifficultyLevel = "auto"
    node_count: int
    edge_count: int
    cached_question_count: int = 0
    settings: WorkspaceBKTSettings
    created_at: datetime
    updated_at: datetime


class PublicWorkspaceListResponse(BaseModel):
    """Response returned by GET /api/public/workspaces."""

    workspaces: list[PublicWorkspaceSummary] = Field(default_factory=list)


class NodeMasteryRead(BaseModel):
    """Per-concept mastery state for a user within a workspace."""

    node_id: UUID
    concept_key: str
    name: str
    p_mastery: float
    attempts: int
    correct_attempts: int
    mastered: bool
    last_practiced_at: datetime | None = None


class WorkspaceMasteryResponse(BaseModel):
    """Response returned by GET /api/workspaces/{id}/mastery."""

    workspace_id: UUID
    user_id: str
    settings: WorkspaceBKTSettings
    nodes: list[NodeMasteryRead] = Field(default_factory=list)


class WorkspaceSettingsUpdateResponse(BaseModel):
    """Response returned by PATCH /api/workspaces/{id}/settings."""

    workspace_id: UUID
    is_public: bool = False
    difficulty_level: WorkspaceDifficultyLevel = "auto"
    settings: WorkspaceBKTSettings
    updated_at: datetime


class WorkspaceDeleteResponse(BaseModel):
    """Response returned by DELETE /api/workspaces/{id}."""

    workspace_id: UUID
    deleted: bool = True
