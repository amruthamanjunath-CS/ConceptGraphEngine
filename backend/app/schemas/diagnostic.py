"""Pydantic v2 schemas for diagnostic question generation, BKT updates, and root-gap traces."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator


class GeneratedQuestionPayload(BaseModel):
    """Structured LLM output for a diagnostic question and root-gap micro-explanation."""

    question_type: Literal["mcq", "short_answer"]
    question_text: str = Field(min_length=1)
    options: list[str] = Field(default_factory=list)
    correct_answer: str = Field(min_length=1)
    accepted_answers: list[str] = Field(default_factory=list)
    micro_explanation: str = Field(min_length=1)

    @model_validator(mode="after")
    def validate_question_structure(self) -> "GeneratedQuestionPayload":
        """Ensure MCQ options match correct_answer and short-answer payloads are normalized."""
        cleaned_correct = self.correct_answer.strip()
        if not cleaned_correct:
            raise ValueError("correct_answer must not be blank.")
        self.correct_answer = cleaned_correct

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
        else:
            self.options = []
            cleaned_accepted = [ans.strip() for ans in self.accepted_answers if ans.strip()]
            if not any(ans.casefold() == cleaned_correct.casefold() for ans in cleaned_accepted):
                cleaned_accepted.insert(0, cleaned_correct)
            self.accepted_answers = cleaned_accepted

        return self


class DiagnosticNextRequest(BaseModel):
    """Request payload for selecting and generating the next diagnostic question."""

    user_id: str = Field(min_length=1, max_length=128)
    target_node_id: UUID | None = None
    failed_node_id: UUID | None = None
    question_type: Literal["mcq", "short_answer"] | None = None


class DiagnosticQuestionPublic(BaseModel):
    """Public diagnostic question returned to the learner without exposing correct_answer."""

    question_id: UUID
    node_id: UUID
    concept_key: str
    concept_name: str
    question_type: Literal["mcq", "short_answer"]
    question_text: str
    options: list[str] = Field(default_factory=list)


class DiagnosticNextResponse(BaseModel):
    """Response from POST /api/workspaces/{id}/diagnostic/next."""

    workspace_id: UUID
    user_id: str
    all_mastered: bool
    selection_reason: str
    question: DiagnosticQuestionPublic | None = None


class DiagnosticSubmitRequest(BaseModel):
    """Request payload for submitting a learner answer to a generated diagnostic question."""

    user_id: str = Field(min_length=1, max_length=128)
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


class DiagnosticSubmitResponse(BaseModel):
    """Response from POST /api/workspaces/{id}/diagnostic/submit."""

    workspace_id: UUID
    user_id: str
    question_id: UUID
    node_id: UUID
    concept_key: str
    is_correct: bool
    correct_answer: str
    micro_explanation: str
    previous_p_mastery: float
    updated_p_mastery: float
    attempts: int
    correct_attempts: int
    mastered: bool
    root_gap: RootGapStep | None = None
    root_gap_trace: list[RootGapStep] = Field(default_factory=list)
    recommended_next_node_id: UUID | None = None
