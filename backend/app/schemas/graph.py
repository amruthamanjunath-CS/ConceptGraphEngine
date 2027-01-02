"""Pydantic v2 schemas for LLM syllabus graph extraction and API responses."""

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.workspace import (
    WorkspaceBKTSettings,
    WorkspaceDifficultyLevel,
    WorkspaceSourceMode,
)


class ExtractedPdfPage(BaseModel):
    """One page of text transcribed from a scanned/image-only PDF via multimodal LLM."""

    page_number: int = Field(ge=1)
    text: str = Field(default="")


class ExtractedPdfDocumentPayload(BaseModel):
    """Structured OCR/text extraction result for a scanned/image-only PDF."""

    pages: list[ExtractedPdfPage] = Field(default_factory=list)


class ConceptNodePayload(BaseModel):
    """LLM-extracted concept node definition."""

    concept_key: str = Field(
        min_length=1,
        max_length=128,
        description="Short lowercase snake_case identifier unique within the syllabus.",
    )
    name: str = Field(min_length=1, max_length=255)
    description: str = Field(default="")
    difficulty_tier: int | None = Field(default=None, ge=1, le=5)
    tags: list[str] = Field(default_factory=list)
    module_hint: str | None = Field(default=None, max_length=255)
    source_chunk_indices: list[int] = Field(default_factory=list)

    @field_validator("concept_key")
    @classmethod
    def normalize_concept_key(cls, value: str) -> str:
        """Normalize concept keys to trimmed lowercase identifiers."""
        cleaned = value.strip().lower().replace(" ", "_")
        if not cleaned:
            raise ValueError("concept_key must not be empty.")
        return cleaned


class PrerequisiteEdgePayload(BaseModel):
    """LLM-extracted directed prerequisite edge (source_key -> target_key)."""

    source_key: str = Field(
        min_length=1,
        max_length=128,
        description="Prerequisite concept_key that must be learned first.",
    )
    target_key: str = Field(
        min_length=1,
        max_length=128,
        description="Dependent concept_key that requires source_key.",
    )
    weight: float = Field(
        gt=0.0,
        le=1.0,
        description="Dependency strength in (0.0, 1.0]; lower-weight edges are pruned first if cyclic.",
    )
    rationale: str = Field(default="")

    @field_validator("source_key", "target_key")
    @classmethod
    def normalize_edge_key(cls, value: str) -> str:
        """Normalize edge endpoint keys to match normalized concept_key values."""
        cleaned = value.strip().lower().replace(" ", "_")
        if not cleaned:
            raise ValueError("Edge concept key must not be empty.")
        return cleaned


class SyllabusGraphPayload(BaseModel):
    """Structured syllabus graph payload returned by the LLM and validated by Pydantic v2."""

    title: str = Field(min_length=1, max_length=255)
    nodes: list[ConceptNodePayload] = Field(min_length=1)
    edges: list[PrerequisiteEdgePayload] = Field(default_factory=list)


class ConceptNodeRead(BaseModel):
    """Serialized concept node returned by the graph API."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    concept_key: str
    name: str
    description: str
    notes_markdown: str | None = None
    pack_status: str = "queued"
    pack_error: str | None = None
    source_page_ranges: list[str] = Field(default_factory=list)
    question_counts_by_type: dict[str, int] = Field(default_factory=dict)
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class PrerequisiteEdgeRead(BaseModel):
    """Serialized prerequisite edge returned by the graph API."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    source_node_id: UUID
    target_node_id: UUID
    source_key: str
    target_key: str
    weight: float
    rationale: str


class GraphResponse(BaseModel):
    """Full workspace concept DAG returned by GET /api/workspaces/{id}/graph."""

    workspace_id: UUID
    title: str
    source_filename: str
    is_public: bool = False
    ingest_status: str = "completed"
    ingest_progress: int = 100
    ingest_stage: str | None = None
    source_mode: WorkspaceSourceMode = "notes"
    difficulty_level: WorkspaceDifficultyLevel = "auto"
    reference_filename: str | None = None
    reference_style_summary: str | None = None
    enabled_question_types: list[str] = Field(default_factory=list)
    settings: WorkspaceBKTSettings
    nodes: list[ConceptNodeRead]
    edges: list[PrerequisiteEdgeRead]
    topological_order: list[str]
    created_at: datetime
    updated_at: datetime
