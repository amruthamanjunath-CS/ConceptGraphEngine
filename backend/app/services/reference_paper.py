"""Service for extracting verbatim PYQ questions and generating cached exam-ready solutions."""

import logging
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.llm import LLMError, LLMProvider
from app.models.reference_paper_question import ReferencePaperQuestion
from app.models.workspace import Workspace
from app.schemas.reference_paper import (
    ExtractedReferencePaperPayload,
    ReferenceQuestionListResponse,
    ReferenceQuestionRead,
    ReferenceQuestionSolveResponse,
    SolvedReferenceQuestionPayload,
)

EXTRACT_REFERENCE_QUESTIONS_PROMPT_NAME = "extract_reference_questions"
SOLVE_REFERENCE_QUESTION_PROMPT_NAME = "solve_reference_question"

logger = logging.getLogger(__name__)


class ReferenceQuestionNotFoundError(Exception):
    """Raised when a requested reference_paper_questions row does not exist in the workspace."""


def _to_question_read(row: ReferencePaperQuestion) -> ReferenceQuestionRead:
    return ReferenceQuestionRead(
        id=row.id,
        workspace_id=row.workspace_id,
        question_label=row.question_label,
        marks=row.marks,
        question_text=row.question_text,
        solution_markdown=row.solution_markdown,
        status=row.status,  # type: ignore[arg-type]
        display_order=row.display_order,
        created_at=row.created_at,
    )


async def extract_and_store_reference_questions(
    session: AsyncSession,
    settings: Settings,
    llm_provider: LLMProvider | None,
    workspace_id: UUID,
    reference_pdf_bytes: bytes,
    reference_filename: str,
    raw_reference_text: str | None = None,
    replace_existing: bool = False,
) -> list[ReferencePaperQuestion]:
    """Parse exact exam questions from a reference/PYQ PDF and persist them as status='pending'.

    Gracefully returns [] on parsing or LLM errors so optional PYQ extraction never blocks ingest.
    """
    if llm_provider is None or not reference_pdf_bytes:
        return []

    clean_name = (reference_filename.strip() or "reference_paper.pdf")[:255]
    try:
        if raw_reference_text is None:
            from app.services.graph_builder import extract_source_chunks_with_fallback

            chunks, _page_count, _used_vision = await extract_source_chunks_with_fallback(
                pdf_bytes=reference_pdf_bytes,
                filename=clean_name,
                settings=settings,
                llm_provider=llm_provider,
            )
            text = "\n\n".join(ch.content_text for ch in chunks).strip()
        else:
            text = raw_reference_text.strip()

        if not text:
            logger.warning(
                "Reference question extraction skipped for workspace=%s (%s): no extracted text.",
                workspace_id,
                clean_name,
            )
            return []

        if len(text) > settings.max_reference_paper_chars:
            text = text[: settings.max_reference_paper_chars].rstrip()

        extracted = await llm_provider.generate_structured(
            prompt_name=EXTRACT_REFERENCE_QUESTIONS_PROMPT_NAME,
            context={
                "reference_filename": clean_name,
                "max_questions": settings.max_reference_questions_per_paper,
                "reference_text": text,
            },
            response_model=ExtractedReferencePaperPayload,
            temperature=settings.gemini_extraction_temperature,
        )
    except Exception as exc:
        logger.warning(
            "Reference question extraction failed gracefully for workspace=%s (%s): %s",
            workspace_id,
            clean_name,
            exc,
        )
        return []

    cleaned_items = []
    for item in extracted.questions[: settings.max_reference_questions_per_paper]:
        q_text = item.question_text.strip()
        if not q_text:
            continue
        label = (item.question_label.strip() or f"Q{len(cleaned_items) + 1}")[:64]
        marks = item.marks.strip()[:32] if item.marks and item.marks.strip() else None
        cleaned_items.append((label, marks, q_text))

    if not cleaned_items:
        logger.info(
            "Reference paper %s for workspace=%s yielded 0 recognizable exam questions.",
            clean_name,
            workspace_id,
        )
        return []

    if replace_existing:
        await session.execute(
            delete(ReferencePaperQuestion).where(
                ReferencePaperQuestion.workspace_id == workspace_id
            )
        )

    rows: list[ReferencePaperQuestion] = []
    for order_idx, (label, marks, q_text) in enumerate(cleaned_items):
        row = ReferencePaperQuestion(
            workspace_id=workspace_id,
            question_label=label,
            marks=marks,
            question_text=q_text,
            solution_markdown=None,
            status="pending",
            display_order=order_idx,
        )
        session.add(row)
        rows.append(row)

    await session.commit()
    logger.info(
        "Stored %d reference paper question(s) for workspace=%s (%s).",
        len(rows),
        workspace_id,
        clean_name,
    )
    return rows


async def _load_owned_workspace(
    session: AsyncSession,
    workspace_id: UUID,
    owner_id: UUID | None = None,
) -> Workspace:
    from app.services.graph_builder import WorkspaceNotFoundError

    stmt = select(Workspace).where(Workspace.id == workspace_id)
    if owner_id is not None:
        stmt = stmt.where(Workspace.owner_id == owner_id)
    workspace = (await session.execute(stmt)).scalar_one_or_none()
    if workspace is None:
        raise WorkspaceNotFoundError(f"Workspace {workspace_id} not found.")
    return workspace


async def list_reference_questions(
    session: AsyncSession,
    workspace_id: UUID,
    owner_id: UUID | None = None,
) -> ReferenceQuestionListResponse:
    """List extracted reference/PYQ questions and cached solutions in display_order."""
    workspace = await _load_owned_workspace(session, workspace_id, owner_id=owner_id)
    stmt = (
        select(ReferencePaperQuestion)
        .where(ReferencePaperQuestion.workspace_id == workspace_id)
        .order_by(ReferencePaperQuestion.display_order.asc(), ReferencePaperQuestion.created_at.asc())
    )
    rows = list((await session.execute(stmt)).scalars().all())

    solved_count = sum(1 for r in rows if r.status == "solved")
    failed_count = sum(1 for r in rows if r.status == "failed")
    pending_count = len(rows) - solved_count - failed_count

    return ReferenceQuestionListResponse(
        workspace_id=workspace.id,
        reference_filename=workspace.reference_filename,
        total_count=len(rows),
        solved_count=solved_count,
        pending_count=pending_count,
        failed_count=failed_count,
        questions=[_to_question_read(row) for row in rows],
    )


async def solve_reference_question(
    session: AsyncSession,
    llm_provider: LLMProvider,
    settings: Settings,
    workspace_id: UUID,
    question_id: UUID,
    owner_id: UUID | None = None,
) -> ReferenceQuestionSolveResponse:
    """Solve one extracted PYQ question (or return cached solution if already solved)."""
    workspace = await _load_owned_workspace(session, workspace_id, owner_id=owner_id)

    row = (
        await session.execute(
            select(ReferencePaperQuestion).where(
                ReferencePaperQuestion.id == question_id,
                ReferencePaperQuestion.workspace_id == workspace_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise ReferenceQuestionNotFoundError(
            f"Reference question {question_id} not found in workspace {workspace_id}."
        )

    async def _counts() -> tuple[int, int]:
        total = int(
            (
                await session.execute(
                    select(func.count(ReferencePaperQuestion.id)).where(
                        ReferencePaperQuestion.workspace_id == workspace_id
                    )
                )
            ).scalar_one()
        )
        solved = int(
            (
                await session.execute(
                    select(func.count(ReferencePaperQuestion.id)).where(
                        ReferencePaperQuestion.workspace_id == workspace_id,
                        ReferencePaperQuestion.status == "solved",
                    )
                )
            ).scalar_one()
        )
        return solved, total

    # Return cached solution immediately without calling the LLM
    if row.status == "solved" and row.solution_markdown and row.solution_markdown.strip():
        solved_count, total_count = await _counts()
        return ReferenceQuestionSolveResponse(
            question=_to_question_read(row),
            cached=True,
            solved_count=solved_count,
            total_count=total_count,
        )

    try:
        solved_payload = await llm_provider.generate_structured(
            prompt_name=SOLVE_REFERENCE_QUESTION_PROMPT_NAME,
            context={
                "workspace_title": workspace.title,
                "reference_style_summary": (workspace.reference_style_summary or "").strip()
                or "None provided.",
                "question_label": row.question_label,
                "marks": row.marks or "Not specified",
                "question_text": row.question_text,
            },
            response_model=SolvedReferenceQuestionPayload,
            thinking_budget=settings.gemini_diagnostic_thinking_budget,
        )
    except LLMError:
        row.status = "failed"
        await session.commit()
        raise

    cleaned_solution = solved_payload.solution_markdown.strip()
    if not cleaned_solution:
        row.status = "failed"
        await session.commit()
        raise LLMError("Model returned an empty solution.")

    row.solution_markdown = cleaned_solution
    row.status = "solved"
    await session.commit()
    await session.refresh(row)

    solved_count, total_count = await _counts()
    return ReferenceQuestionSolveResponse(
        question=_to_question_read(row),
        cached=False,
        solved_count=solved_count,
        total_count=total_count,
    )
