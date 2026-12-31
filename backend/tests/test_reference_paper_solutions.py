"""Offline pytest tests for Past Paper Solutions extraction, listing, solving, caching, and failure handling."""

import importlib.util
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api.routes.workspaces import get_llm_dependency, get_workspaces_session_factory
from app.core.config import get_settings
from app.core.database import get_db_session
from app.core.llm import LLMError, LLMProvider, LLMRateLimitError, load_prompt
from app.main import create_app
from app.models import Base
from app.models.reference_paper_question import ReferencePaperQuestion
from app.models.workspace import Workspace
from app.schemas.diagnostic import GeneratedQuestionPayload, StudyPackPayload
from app.schemas.graph import (
    ConceptNodePayload,
    ExtractedPdfDocumentPayload,
    ExtractedPdfPage,
    SyllabusGraphPayload,
)
from app.schemas.reference_paper import (
    ExtractedReferencePaperPayload,
    ExtractedReferenceQuestionPayload,
    SolvedReferenceQuestionPayload,
)
from app.schemas.workspace import ReferencePaperStylePayload
from tests.conftest import build_pdf_bytes, create_test_user_and_headers


def _make_shared_engine():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine.sync_engine, "connect")
    def _enable_sqlite_fks(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    return engine


class _SolutionsFakeLLM(LLMProvider):
    """Deterministic fake LLM for testing PYQ question extraction & solution caching."""

    def __init__(
        self,
        settings,
        *,
        extract_exc: Exception | None = None,
        solve_exc: Exception | None = None,
        vision_pages: list[ExtractedPdfPage] | None = None,
    ):
        super().__init__(settings)
        self.calls: list[dict[str, Any]] = []
        self.vision_calls: list[str] = []
        self.extract_exc = extract_exc
        self.solve_exc = solve_exc
        self.vision_pages = vision_pages

    async def extract_text_from_pdf_bytes(
        self,
        pdf_bytes: bytes,
        prompt_name: str,
        context: dict[str, Any],
        response_model,
    ):
        self.vision_calls.append(str(context.get("filename", "")))
        payload = ExtractedPdfDocumentPayload(pages=self.vision_pages or [])
        return response_model.model_validate(payload.model_dump())

    async def generate_structured(
        self,
        prompt_name: str,
        context: dict[str, Any],
        response_model,
        thinking_budget: int | None = None,
        temperature: float | None = None,
    ):
        self.calls.append({"prompt_name": prompt_name, "context": context})

        if prompt_name == "analyze_reference_paper":
            return response_model.model_validate(
                ReferencePaperStylePayload(
                    exam_style_overview="End-semester exam.",
                    phrasing_patterns=["Define", "Write a program"],
                    mark_distribution="2M short, 10M code",
                    difficulty_level="Intermediate",
                    question_balance="50% theory, 50% code",
                    emphasized_topics=["Stacks", "Queues"],
                    distilled_summary="Concise definitions and C implementations.",
                ).model_dump()
            )

        if prompt_name == "extract_reference_questions":
            if self.extract_exc is not None:
                raise self.extract_exc
            return response_model.model_validate(
                ExtractedReferencePaperPayload(
                    questions=[
                        ExtractedReferenceQuestionPayload(
                            question_label="Q1(a)",
                            marks="2M",
                            question_text="Define a circular queue.",
                        ),
                        ExtractedReferenceQuestionPayload(
                            question_label="Q2",
                            marks="10M",
                            question_text="Write a C program to implement enqueue and dequeue in a circular queue.",
                        ),
                    ]
                ).model_dump()
            )

        if prompt_name == "solve_reference_question":
            if self.solve_exc is not None:
                raise self.solve_exc
            return response_model.model_validate(
                SolvedReferenceQuestionPayload(
                    solution_markdown=(
                        f"### Solution for {context['question_label']}\n\n"
                        "**Key Concept:** Modulo wrap-around.\n\n"
                        "```c\nint next = (rear + 1) % N;\n```\n"
                    )
                ).model_dump()
            )

        if prompt_name in ("extract_graph", "extract_graph_syllabus"):
            return response_model.model_validate(
                SyllabusGraphPayload(
                    title="Data Structures",
                    nodes=[
                        ConceptNodePayload(
                            concept_key="circular_queue",
                            name="Circular Queue",
                            description="Fixed-array FIFO queue with modulo wrap-around.",
                            source_chunk_indices=[0],
                        )
                    ],
                    edges=[],
                ).model_dump()
            )

        if prompt_name in ("generate_study_pack", "generate_study_pack_syllabus"):
            return response_model.model_validate(
                StudyPackPayload(
                    notes_markdown="### Circular Queue\nUses modular indexing.",
                    questions=[
                        GeneratedQuestionPayload(
                            question_type="mcq",
                            question_text="What formula wraps rear around?",
                            options=["(rear + 1) % N", "rear + 1", "rear - 1", "N"],
                            correct_answer="(rear + 1) % N",
                            source_page_range=None if prompt_name.endswith("syllabus") else "p. 1",
                            micro_explanation="Modulo wraps back to 0.",
                        )
                    ],
                ).model_dump()
            )

        raise AssertionError(f"Unexpected prompt_name: {prompt_name}")


def _build_test_app(session_factory, test_settings, llm_provider: LLMProvider):
    app = create_app(settings_override=test_settings)

    async def _override_db():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_workspaces_session_factory] = lambda: session_factory
    app.dependency_overrides[get_settings] = lambda: test_settings
    app.dependency_overrides[get_llm_dependency] = lambda: llm_provider
    return app


def test_migration_0009_chains_from_0008() -> None:
    """Verify 0009_reference_paper_solutions revises 0008_workspace_reference_pyq."""
    migration_path = (
        Path(__file__).resolve().parent.parent
        / "alembic"
        / "versions"
        / "0009_reference_paper_solutions.py"
    )
    assert migration_path.is_file()
    spec = importlib.util.spec_from_file_location("mig_0009", migration_path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.revision == "0009_reference_paper_solutions"
    assert module.down_revision == "0008_workspace_reference_pyq"
    assert callable(module.upgrade)
    assert callable(module.downgrade)


def test_reference_paper_prompts_render_cleanly(test_settings) -> None:
    """Both Past Paper prompts should exist and leave zero unrendered placeholders."""
    extract_rendered = load_prompt(
        test_settings.prompts_dir,
        "extract_reference_questions",
        {
            "reference_filename": "pyq.pdf",
            "max_questions": 60,
            "reference_text": "Q1 (2M): Define stack.",
        },
    )
    assert "{{" not in extract_rendered
    assert "verbatim" in extract_rendered

    solve_rendered = load_prompt(
        test_settings.prompts_dir,
        "solve_reference_question",
        {
            "workspace_title": "DSA",
            "reference_style_summary": "None provided.",
            "question_label": "Q1(a)",
            "marks": "10M",
            "question_text": "Write a C program for circular queue.",
        },
    )
    assert "{{" not in solve_rendered
    assert "Time & Space Complexity" in solve_rendered


async def test_ingest_extracts_lists_solves_and_caches_reference_questions(test_settings) -> None:
    """Full lifecycle: ingest extracts pending PYQs, list returns order & counts, solve caches result."""
    engine = _make_shared_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    llm = _SolutionsFakeLLM(test_settings)
    try:
        async with session_factory() as s:
            _owner, owner_headers = await create_test_user_and_headers(
                s, test_settings, email="owner@example.com"
            )
            _other, other_headers = await create_test_user_and_headers(
                s, test_settings, email="other@example.com"
            )

        app = _build_test_app(session_factory, test_settings, llm)
        syllabus_pdf = build_pdf_bytes(
            [
                "Module 1: Linear Data Structures\n"
                "Circular queues reuse freed slots at the front of a fixed-size array by using "
                "modular arithmetic when advancing rear and front indices across operations."
            ]
        )
        pyq_pdf = build_pdf_bytes(
            [
                "University Exam\n"
                "Q1(a) [2M]: Define a circular queue.\n"
                "Q2 [10M]: Write a C program to implement enqueue and dequeue in a circular queue."
            ]
        )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            ingest_resp = await client.post(
                "/api/workspaces/ingest",
                files={
                    "file": ("dsa_notes.pdf", syllabus_pdf, "application/pdf"),
                    "reference_file": ("dsa_pyq.pdf", pyq_pdf, "application/pdf"),
                },
                headers=owner_headers,
            )
            assert ingest_resp.status_code == 202
            ws_id = ingest_resp.json()["workspace_id"]

            # Non-owner gets 404
            forbidden = await client.get(
                f"/api/workspaces/{ws_id}/reference-questions",
                headers=other_headers,
            )
            assert forbidden.status_code == 404

            # Owner lists extracted pending questions in display_order
            list_resp = await client.get(
                f"/api/workspaces/{ws_id}/reference-questions",
                headers=owner_headers,
            )
            assert list_resp.status_code == 200
            list_body = list_resp.json()
            assert list_body["reference_filename"] == "dsa_pyq.pdf"
            assert list_body["total_count"] == 2
            assert list_body["solved_count"] == 0
            assert list_body["pending_count"] == 2
            assert [q["question_label"] for q in list_body["questions"]] == ["Q1(a)", "Q2"]
            assert [q["display_order"] for q in list_body["questions"]] == [0, 1]
            assert all(q["status"] == "pending" for q in list_body["questions"])

            q2_id = list_body["questions"][1]["id"]

            # Solve Q2 -> persists solution, cached=False
            solve_1 = await client.post(
                f"/api/workspaces/{ws_id}/reference-questions/{q2_id}/solve",
                headers=owner_headers,
            )
            assert solve_1.status_code == 200
            body_1 = solve_1.json()
            assert body_1["cached"] is False
            assert body_1["solved_count"] == 1
            assert body_1["total_count"] == 2
            assert body_1["question"]["status"] == "solved"
            assert "```c" in body_1["question"]["solution_markdown"]

            solve_calls_after_first = sum(
                1 for c in llm.calls if c["prompt_name"] == "solve_reference_question"
            )
            assert solve_calls_after_first == 1

            # Re-solve Q2 -> cached=True, ZERO extra LLM calls
            solve_2 = await client.post(
                f"/api/workspaces/{ws_id}/reference-questions/{q2_id}/solve",
                headers=owner_headers,
            )
            assert solve_2.status_code == 200
            body_2 = solve_2.json()
            assert body_2["cached"] is True
            assert body_2["question"]["solution_markdown"] == body_1["question"]["solution_markdown"]

            solve_calls_after_second = sum(
                1 for c in llm.calls if c["prompt_name"] == "solve_reference_question"
            )
            assert solve_calls_after_second == 1
    finally:
        await engine.dispose()


async def test_ingest_succeeds_gracefully_when_pyq_question_extraction_fails(test_settings) -> None:
    """Formatting/LLM failure in extract_reference_questions must NOT block syllabus ingestion."""
    engine = _make_shared_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    llm = _SolutionsFakeLLM(test_settings, extract_exc=LLMError("Unparseable paper layout"))
    try:
        async with session_factory() as s:
            _user, headers = await create_test_user_and_headers(s, test_settings)

        app = _build_test_app(session_factory, test_settings, llm)
        syllabus_pdf = build_pdf_bytes(
            [
                "Module 1: Linear Data Structures\n"
                "Circular queues wrap indices using modulo arithmetic so memory is reused cleanly."
            ]
        )
        weird_pyq_pdf = build_pdf_bytes(["Some scanned garbled sheet with enough characters to parse."])

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            resp = await client.post(
                "/api/workspaces/ingest",
                files={
                    "file": ("notes.pdf", syllabus_pdf, "application/pdf"),
                    "reference_file": ("weird_pyq.pdf", weird_pyq_pdf, "application/pdf"),
                },
                headers=headers,
            )
            assert resp.status_code == 202
            ws_id = resp.json()["workspace_id"]

            list_resp = await client.get(
                f"/api/workspaces/{ws_id}/reference-questions",
                headers=headers,
            )
            assert list_resp.status_code == 200
            assert list_resp.json()["total_count"] == 0
            assert list_resp.json()["questions"] == []
    finally:
        await engine.dispose()


async def test_scanned_reference_pdf_invokes_vision_only_once(test_settings) -> None:
    """Uploading a scanned PYQ PDF should reuse extracted text for style & question extraction."""
    engine = _make_shared_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    llm = _SolutionsFakeLLM(
        test_settings,
        vision_pages=[
            ExtractedPdfPage(
                page_number=1,
                text="Q1(a) [2M]: Define circular queue.\nQ2 [10M]: Write C code for enqueue/dequeue.",
            )
        ],
    )
    try:
        async with session_factory() as s:
            _user, headers = await create_test_user_and_headers(s, test_settings)

        app = _build_test_app(session_factory, test_settings, llm)
        syllabus_pdf = build_pdf_bytes(
            [
                "Module 1: Linear Data Structures\n"
                "Circular queues wrap indices using modulo arithmetic so freed front slots in a "
                "fixed-capacity array are reused cleanly in constant time without shifting elements."
            ]
        )
        scanned_pyq = build_pdf_bytes([""])

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            resp = await client.post(
                "/api/workspaces/ingest",
                files={
                    "file": ("notes.pdf", syllabus_pdf, "application/pdf"),
                    "reference_file": ("scanned_pyq.pdf", scanned_pyq, "application/pdf"),
                },
                headers=headers,
            )
            assert resp.status_code == 202
            assert llm.vision_calls == ["scanned_pyq.pdf"]
    finally:
        await engine.dispose()


async def test_solve_marks_failed_on_llm_error_and_recovers_on_retry(test_settings) -> None:
    """When solving fails with 429, row status becomes 'failed' and succeeds cleanly on retry."""
    engine = _make_shared_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    llm = _SolutionsFakeLLM(test_settings, solve_exc=LLMRateLimitError("429 quota reached"))
    try:
        async with session_factory() as s:
            user, headers = await create_test_user_and_headers(s, test_settings)
            ws = Workspace(
                owner_id=user.id,
                title="DSA",
                source_filename="dsa.pdf",
                reference_filename="dsa_pyq.pdf",
                enabled_question_types=["mcq"],
                settings={
                    "p_init": 0.25,
                    "p_transit": 0.15,
                    "p_slip": 0.1,
                    "p_guess": 0.2,
                    "mastery_threshold": 0.85,
                },
            )
            s.add(ws)
            await s.flush()
            q = ReferencePaperQuestion(
                workspace_id=ws.id,
                question_label="Q1",
                marks="5M",
                question_text="Compare linear and circular queues.",
                status="pending",
                display_order=0,
            )
            s.add(q)
            await s.commit()
            ws_id, q_id = ws.id, q.id

        app = _build_test_app(session_factory, test_settings, llm)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            fail_resp = await client.post(
                f"/api/workspaces/{ws_id}/reference-questions/{q_id}/solve",
                headers=headers,
            )
            assert fail_resp.status_code == 429

            list_after_fail = await client.get(
                f"/api/workspaces/{ws_id}/reference-questions",
                headers=headers,
            )
            assert list_after_fail.json()["failed_count"] == 1
            assert list_after_fail.json()["questions"][0]["status"] == "failed"

            # Now clear error and retry
            llm.solve_exc = None
            retry_resp = await client.post(
                f"/api/workspaces/{ws_id}/reference-questions/{q_id}/solve",
                headers=headers,
            )
            assert retry_resp.status_code == 200
            assert retry_resp.json()["question"]["status"] == "solved"
            assert retry_resp.json()["cached"] is False
    finally:
        await engine.dispose()
