"""Pydantic v2 schemas for extracted reference/PYQ paper questions and cached solutions."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

ReferenceQuestionStatus = Literal["pending", "solved", "failed"]


class ExtractedReferenceQuestionPayload(BaseModel):
    """One verbatim exam question extracted from a reference/PYQ PDF."""

    question_label: str = Field(min_length=1, max_length=64)
    marks: str | None = Field(default=None, max_length=32)
    question_text: str = Field(min_length=1)


class ExtractedReferencePaperPayload(BaseModel):
    """Structured LLM output containing all real exam questions from a reference/PYQ paper."""

    questions: list[ExtractedReferenceQuestionPayload] = Field(default_factory=list)


class SolvedReferenceQuestionPayload(BaseModel):
    """Structured LLM output containing an exam-ready Markdown solution for one PYQ question."""

    solution_markdown: str = Field(min_length=1)


class ReferenceQuestionRead(BaseModel):
    """Serialized reference_paper_questions row returned to the frontend."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    workspace_id: UUID
    question_label: str
    marks: str | None = None
    question_text: str
    solution_markdown: str | None = None
    status: ReferenceQuestionStatus = "pending"
    display_order: int = 0
    created_at: datetime


class ReferenceQuestionListResponse(BaseModel):
    """Response from GET /api/workspaces/{workspace_id}/reference-questions."""

    workspace_id: UUID
    reference_filename: str | None = None
    total_count: int = 0
    solved_count: int = 0
    pending_count: int = 0
    failed_count: int = 0
    questions: list[ReferenceQuestionRead] = Field(default_factory=list)


class ReferenceQuestionSolveResponse(BaseModel):
    """Response from POST /api/workspaces/{workspace_id}/reference-questions/{question_id}/solve."""

    question: ReferenceQuestionRead
    cached: bool = False
    solved_count: int = 0
    total_count: int = 0
