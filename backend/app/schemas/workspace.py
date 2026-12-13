"""Pydantic v2 schemas for workspace configuration and ingestion responses."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.core.config import Settings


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
    node_count: int
    edge_count: int
    dropped_edges: list[RemovedEdgeInfo] = Field(default_factory=list)
    settings: WorkspaceBKTSettings
    created_at: datetime
