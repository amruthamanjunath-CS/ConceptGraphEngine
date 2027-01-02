"""Pydantic v2 schemas for multi-format questions, study packs, BKT updates, and root-gap traces."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

QuestionType = Literal["mcq", "short_answer", "long_answer", "applied"]
SUPPORTED_QUESTION_TYPES: tuple[QuestionType, ...] = (
    "mcq",
    "short_answer",
    "long_answer",
    "applied",
)


class GeneratedQuestionPayload(BaseModel):
    """Structured LLM output for a diagnostic or study-pack question."""

    question_type: QuestionType
    question_text: str = Field(min_length=1)
    options: list[str] = Field(default_factory=list)
    correct_answer: str = Field(min_length=1)
    accepted_answers: list[str] = Field(default_factory=list)
    required_keywords: list[str] = Field(default_factory=list)
    model_answer: str | None = None
    source_page_range: str | None = None
    micro_explanation: str = Field(min_length=1)

    @model_validator(mode="after")
    def validate_question_structure(self) -> "GeneratedQuestionPayload":
        """Normalize MCQ options/correct_answer and non-MCQ keywords/accepted_answers."""
        cleaned_correct = self.correct_answer.strip()
        if not cleaned_correct:
            raise ValueError("correct_answer must not be blank.")
        self.correct_answer = cleaned_correct

        cleaned_keywords: list[str] = []
        seen_kw: set[str] = set()
        for kw in self.required_keywords:
            stripped = kw.strip()
            if stripped and stripped.casefold() not in seen_kw:
                seen_kw.add(stripped.casefold())
                cleaned_keywords.append(stripped)
        self.required_keywords = cleaned_keywords

        if self.model_answer is not None:
            cleaned_model = self.model_answer.strip()
            self.model_answer = cleaned_model or None

        if self.source_page_range is not None:
            cleaned_page = self.source_page_range.strip()
            self.source_page_range = cleaned_page or None

        if self.question_type == "mcq":
            cleaned_options = [opt.strip() for opt in self.options if opt.strip()]
            if len(cleaned_options) < 2:
                raise ValueError("MCQ questions must provide at least 2 non-empty options.")
            self.options = cleaned_options
            lookup = {opt.casefold(): opt for opt in cleaned_options}
            matched = lookup.get(cleaned_correct.casefold())
            if matched is None:
                raise ValueError("MCQ correct_answer must match one of the provided options.")
            self.correct_answer = matched
            self.required_keywords = []
        else:
            self.options = []
            cleaned_accepted = [ans.strip() for ans in self.accepted_answers if ans.strip()]
            if not any(ans.casefold() == cleaned_correct.casefold() for ans in cleaned_accepted):
                cleaned_accepted.insert(0, cleaned_correct)
            self.accepted_answers = cleaned_accepted
            if self.model_answer is None:
                self.model_answer = cleaned_correct

        return self


class StudyPackPayload(BaseModel):
    """Structured LLM output for a concept's simplified notes and dynamic question bank."""

    notes_markdown: str = Field(min_length=1)
    questions: list[GeneratedQuestionPayload] = Field(default_factory=list)


class FormatQuestionsPayload(BaseModel):
    """Structured LLM output for on-demand question generation in a single format."""

    questions: list[GeneratedQuestionPayload] = Field(default_factory=list)


class NodePrioritizeResponse(BaseModel):
    """Response from POST /api/workspaces/{id}/nodes/{node_id}/prioritize."""

    workspace_id: UUID
    node_id: UUID
    pack_status: str
    prioritized: bool
    message: str


class NodeRetryPackResponse(BaseModel):
    """Response from POST /api/workspaces/{id}/nodes/{node_id}/retry-pack."""

    workspace_id: UUID
    node_id: UUID
    pack_status: str
    pack_error: str | None = None
    scheduled: bool
    message: str


class NodeGenerateFormatRequest(BaseModel):
    """Request payload for POST /api/workspaces/{id}/nodes/{node_id}/generate-format."""

    question_type: QuestionType


class NodeGenerateFormatResponse(BaseModel):
    """Response from POST /api/workspaces/{id}/nodes/{node_id}/generate-format."""

    workspace_id: UUID
    node_id: UUID
    question_type: QuestionType
    generated_count: int
    total_count_for_format: int


class NodeGenerateMoreRequest(BaseModel):
    """Request payload for POST /api/workspaces/{id}/nodes/{node_id}/generate-more."""

    question_type: QuestionType
    count: int = Field(default=3, ge=1)
    focus_hint: str | None = None


class NodeGenerateMoreResponse(BaseModel):
    """Response from POST /api/workspaces/{id}/nodes/{node_id}/generate-more."""

    workspace_id: UUID
    node_id: UUID
    question_type: QuestionType
    generated_count: int
    total_count_for_format: int
    total_node_questions: int = 0
    skipped_duplicates: int = 0
    questions: list["DiagnosticQuestionPublic"] = Field(default_factory=list)


class DiagnosticNextRequest(BaseModel):
    """Request payload for selecting and returning the next diagnostic question."""

    target_node_id: UUID | None = None
    locked_node_id: UUID | None = None
    failed_node_id: UUID | None = None
    question_type: QuestionType | None = None
    allow_repeat: bool = False


class DiagnosticQuestionPublic(BaseModel):
    """Public diagnostic question returned to the learner (omits MCQ correct_answer)."""

    question_id: UUID
    node_id: UUID
    concept_key: str
    concept_name: str
    question_type: QuestionType
    question_text: str
    options: list[str] = Field(default_factory=list)
    required_keywords: list[str] = Field(default_factory=list)
    model_answer: str | None = None
    source_page_range: str | None = None
    origin: str = "study_pack"


class DiagnosticNextResponse(BaseModel):
    """Response from POST /api/workspaces/{id}/diagnostic/next."""

    workspace_id: UUID
    user_id: str
    status: Literal[
        "ok",
        "topic_exhausted",
        "all_mastered",
        "format_not_generated",
        "remediation_pending",
    ] = "ok"
    all_mastered: bool
    selection_reason: str
    locked_node_id: UUID | None = None
    available_unseen_count: int = 0
    total_question_count: int = 0
    remediation_pending: bool = False
    pack_status: str | None = None
    question: DiagnosticQuestionPublic | None = None


class DiagnosticSubmitRequest(BaseModel):
    """Request payload for submitting a learner answer to a generated diagnostic question."""

    question_id: UUID
    user_answer: str = Field(min_length=1)


class RootGapStep(BaseModel):
    """One node along the backward prerequisite path from failed concept to root gap."""

    node_id: UUID
    concept_key: str
    name: str
    p_mastery: float
    mastery_threshold: float
    depth: int
    edge_weight: float | None = None


GradingStatus = Literal["correct", "partial", "incorrect"]


class SemanticKeywordCheckPayload(BaseModel):
    """Structured LLM output verifying semantically matched missing keywords."""

    matched_missing_keywords: list[str] = Field(default_factory=list)
    note: str | None = None


class DiagnosticSubmitResponse(BaseModel):
    """Response from POST /api/workspaces/{id}/diagnostic/submit."""

    workspace_id: UUID
    user_id: str
    question_id: UUID
    node_id: UUID
    concept_key: str
    is_correct: bool
    grading_status: GradingStatus = "incorrect"
    score_percent: int = Field(default=0, ge=0, le=100)
    feedback_note: str | None = None
    correct_answer: str
    model_answer: str | None = None
    required_keywords: list[str] = Field(default_factory=list)
    matched_keywords: list[str] = Field(default_factory=list)
    missing_keywords: list[str] = Field(default_factory=list)
    source_page_range: str | None = None
    micro_explanation: str
    previous_p_mastery: float
    updated_p_mastery: float
    attempts: int
    correct_attempts: int
    mastered: bool
    root_gap: RootGapStep | None = None
    root_gap_trace: list[RootGapStep] = Field(default_factory=list)
    recommended_next_node_id: UUID | None = None


class DemoQuestionRequest(BaseModel):
    """Request payload for fetching a cached sample question in guest preview mode."""

    target_node_id: UUID | None = None
    question_type: QuestionType | None = None
    exclude_question_ids: list[UUID] = Field(default_factory=list)


class DemoQuestionItem(BaseModel):
    """Cached diagnostic question payload for stateless in-memory guest grading."""

    question_id: UUID
    node_id: UUID
    concept_key: str
    concept_name: str
    question_type: QuestionType
    question_text: str
    options: list[str] = Field(default_factory=list)
    correct_answer: str
    accepted_answers: list[str] = Field(default_factory=list)
    required_keywords: list[str] = Field(default_factory=list)
    model_answer: str | None = None
    source_page_range: str | None = None
    origin: str = "study_pack"
    micro_explanation: str


class DemoQuestionResponse(BaseModel):
    """Response from POST /api/public/workspaces/{id}/demo-question."""

    workspace_id: UUID
    has_question: bool
    question: DemoQuestionItem | None = None
    available_count: int = 0


class AnswerDraftUpsertRequest(BaseModel):
    """Request payload for saving or clearing a cloud-synced answer draft."""

    draft_text: str


class AnswerDraftResponse(BaseModel):
    """Response payload for loading or saving a cloud-synced answer draft."""

    question_id: UUID
    draft_text: str
    updated_at: datetime | None = None


class AnswerDraftDeleteResponse(BaseModel):
    """Response payload for deleting a cloud-synced answer draft."""

    question_id: UUID
    deleted: bool
