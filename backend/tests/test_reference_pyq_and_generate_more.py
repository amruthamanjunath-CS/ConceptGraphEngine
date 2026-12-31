"""Offline tests for optional PYQ/reference style extraction and non-duplicate generate-more."""

import importlib.util
from pathlib import Path
import random
from typing import Any
from uuid import UUID

import httpx
import pytest
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api.routes.workspaces import get_llm_dependency, get_workspaces_session_factory
from app.core.config import get_settings
from app.core.database import get_db_session
from app.core.llm import LLMProvider
from app.main import create_app
from app.models import Base
from app.models.concept_node import ConceptNode
from app.models.diagnostic_question import DiagnosticQuestion
from app.models.source_chunk import SourceChunk
from app.models.workspace import Workspace
from app.schemas.diagnostic import (
    FormatQuestionsPayload,
    GeneratedQuestionPayload,
    StudyPackPayload,
)
from app.schemas.graph import (
    ConceptNodePayload,
    ExtractedPdfDocumentPayload,
    ExtractedPdfPage,
    SyllabusGraphPayload,
)
from app.schemas.workspace import ReferencePaperStylePayload
from app.services.diagnostic import generate_remediation_question_task
from app.services.graph_builder import analyze_reference_paper_style
from app.services.study_pack import _shuffle_mcq_options
from tests.conftest import build_pdf_bytes, create_test_user_and_headers, make_test_settings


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


class _PyqFakeLLM(LLMProvider):
    """Deterministic fake LLM capturing prompt names, contexts, and optional vision calls."""

    def __init__(
        self,
        settings,
        *,
        vision_pages: list[ExtractedPdfPage] | None = None,
        more_questions: list[GeneratedQuestionPayload] | None = None,
    ):
        super().__init__(settings)
        self.calls: list[dict[str, Any]] = []
        self.vision_calls: list[dict[str, Any]] = []
        self.vision_pages = vision_pages
        self.more_questions = more_questions

    async def extract_text_from_pdf_bytes(
        self,
        pdf_bytes: bytes,
        prompt_name: str,
        context: dict[str, Any],
        response_model,
    ):
        self.vision_calls.append(
            {"prompt_name": prompt_name, "context": context, "bytes_len": len(pdf_bytes)}
        )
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
        self.calls.append(
            {
                "prompt_name": prompt_name,
                "context": context,
                "temperature": temperature,
            }
        )
        if prompt_name == "analyze_reference_paper":
            payload = ReferencePaperStylePayload(
                exam_style_overview="Formal university end-semester engineering exam.",
                phrasing_patterns=["Derive", "Compare", "Trace", "Write a program"],
                mark_distribution="2-mark definitions, 5-mark comparisons, 10-mark code/numericals",
                difficulty_level="Intermediate applied",
                question_balance="40% theory, 35% numericals, 25% C code",
                emphasized_topics=["Circular Queue", "Time Complexity"],
                distilled_summary=(
                    "University end-sem style favoring concise comparisons, step-by-step "
                    "numericals, and C implementation traces."
                ),
            )
            return response_model.model_validate(payload.model_dump())

        if prompt_name in ("extract_graph", "extract_graph_syllabus"):
            graph_payload = SyllabusGraphPayload(
                title="Data Structures",
                nodes=[
                    ConceptNodePayload(
                        concept_key="circular_queue",
                        name="Circular Queue",
                        description="FIFO queue using modular wrap-around in a fixed array.",
                        source_chunk_indices=[0],
                    )
                ],
                edges=[],
            )
            return response_model.model_validate(graph_payload.model_dump())

        if prompt_name in ("generate_study_pack", "generate_study_pack_syllabus"):
            pack = StudyPackPayload(
                notes_markdown="**Covers:** Circular queue wrap-around.\n\n### Core Rule\nUse modulo.",
                questions=[
                    GeneratedQuestionPayload(
                        question_type="mcq",
                        question_text="What condition indicates a full circular queue of size N?",
                        options=[
                            "(rear + 1) % N == front",
                            "rear == front",
                            "front == -1",
                            "rear == N",
                        ],
                        correct_answer="(rear + 1) % N == front",
                        source_page_range=None if prompt_name.endswith("syllabus") else "p. 1",
                        micro_explanation="Modulo wrap-around checks if advancing rear collides with front.",
                    )
                ],
            )
            return response_model.model_validate(pack.model_dump())

        if prompt_name == "generate_remediation_question":
            q = GeneratedQuestionPayload(
                question_type=context["target_question_type"],
                question_text="Trace a 4-slot circular queue after enqueueing 3 items and dequeueing 1.",
                options=["front=1, rear=2", "front=0, rear=2", "front=1, rear=3", "front=2, rear=0"],
                correct_answer="front=1, rear=2",
                source_page_range="p. 1",
                micro_explanation="Dequeue increments front to 1 while rear remains at index 2.",
            )
            return response_model.model_validate(q.model_dump())

        if prompt_name == "generate_more_questions":
            items = self.more_questions
            if items is None:
                items = [
                    GeneratedQuestionPayload(
                        question_type=context["target_question_type"],
                        question_text="Which index update prevents overflow false positives in a circular queue?",
                        options=[
                            "rear = (rear + 1) % capacity",
                            "rear = rear + 1",
                            "front = front - 1",
                            "rear = capacity",
                        ],
                        correct_answer="rear = (rear + 1) % capacity",
                        source_page_range="p. 1",
                        micro_explanation="Modulo wraps rear back to slot 0 when space is freed at the front.",
                    ),
                    GeneratedQuestionPayload(
                        question_type=context["target_question_type"],
                        question_text="What is the time complexity of enqueue in a circular queue?",
                        options=["O(1)", "O(n)", "O(log n)", "O(n^2)"],
                        correct_answer="O(1)",
                        source_page_range="p. 1",
                        micro_explanation="Updating rear modulo capacity takes constant time.",
                    ),
                    GeneratedQuestionPayload(
                        question_type=context["target_question_type"],
                        question_text="How is an empty circular queue represented when resetting after last dequeue?",
                        options=[
                            "front = -1 and rear = -1",
                            "front = 0 and rear = N",
                            "front = N and rear = 0",
                            "front = 1 and rear = 1",
                        ],
                        correct_answer="front = -1 and rear = -1",
                        source_page_range="p. 1",
                        micro_explanation="Both pointers reset to -1 once the final element is removed.",
                    ),
                ]
            batch = FormatQuestionsPayload(questions=items)
            return response_model.model_validate(batch.model_dump())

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


def test_migration_0008_chains_from_0007() -> None:
    """Verify 0008_workspace_reference_pyq revises 0007_workspace_source_mode cleanly."""
    migration_path = (
        Path(__file__).resolve().parent.parent
        / "alembic"
        / "versions"
        / "0008_workspace_reference_pyq.py"
    )
    assert migration_path.is_file()
    spec = importlib.util.spec_from_file_location("mig_0008", migration_path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.revision == "0008_workspace_reference_pyq"
    assert module.down_revision == "0007_workspace_source_mode"
    assert callable(module.upgrade)
    assert callable(module.downgrade)


async def test_ingest_without_reference_paper_behaves_identically(test_settings) -> None:
    """Uploading only a syllabus PDF should skip analyze_reference_paper and leave fields null."""
    engine = _make_shared_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    llm = _PyqFakeLLM(test_settings)
    try:
        async with session_factory() as s:
            _user, headers = await create_test_user_and_headers(s, test_settings)

        app = _build_test_app(session_factory, test_settings, llm)
        pdf = build_pdf_bytes(
            [
                "Module 1: Linear Data Structures\n"
                "Circular queues solve the wasted space issue of linear array queues by wrapping "
                "the rear pointer back to index zero using modular arithmetic operations carefully."
            ]
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            resp = await client.post(
                "/api/workspaces/ingest",
                files={"file": ("notes.pdf", pdf, "application/pdf")},
                headers=headers,
            )
            assert resp.status_code == 202
            body = resp.json()
            assert body["reference_filename"] is None
            assert body["reference_style_summary"] is None

            ws_id = body["workspace_id"]
            graph_resp = await client.get(f"/api/workspaces/{ws_id}/graph", headers=headers)
            assert graph_resp.status_code == 200
            assert graph_resp.json()["reference_filename"] is None
            assert graph_resp.json()["reference_style_summary"] is None

        assert not any(c["prompt_name"] == "analyze_reference_paper" for c in llm.calls)
        pack_calls = [
            c
            for c in llm.calls
            if c["prompt_name"] in ("generate_study_pack", "generate_study_pack_syllabus")
        ]
        assert pack_calls
        assert pack_calls[0]["context"]["reference_style_summary"] == "None provided."
    finally:
        await engine.dispose()


async def test_ingest_with_reference_pdf_and_hint_injects_style_summary(test_settings) -> None:
    """Optional PYQ PDF + focus hint should distill summary once, expose on API, and inject into prompts."""
    engine = _make_shared_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    llm = _PyqFakeLLM(test_settings)
    try:
        async with session_factory() as s:
            _user, headers = await create_test_user_and_headers(s, test_settings)

        app = _build_test_app(session_factory, test_settings, llm)
        syllabus_pdf = build_pdf_bytes(
            [
                "Module 1: Linear Data Structures\n"
                "Circular queues wrap the rear pointer using modulo capacity so freed front slots "
                "can be reused in constant time without shifting elements across the array."
            ]
        )
        pyq_pdf = build_pdf_bytes(
            [
                "End Semester Examination — 100 Marks\n"
                "Q1 (2M): Define a circular queue.\n"
                "Q2 (5M): Compare linear queue and circular queue.\n"
                "Q3 (10M): Write a C program to implement enqueue and dequeue with wrap-around."
            ]
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            resp = await client.post(
                "/api/workspaces/ingest",
                files={
                    "file": ("dsa_notes.pdf", syllabus_pdf, "application/pdf"),
                    "reference_file": ("dsa_pyq_2025.pdf", pyq_pdf, "application/pdf"),
                },
                data={"question_focus_hint": "10-mark numericals and C code"},
                headers=headers,
            )
            assert resp.status_code == 202
            body = resp.json()
            assert body["reference_filename"] == "dsa_pyq_2025.pdf"
            assert body["reference_style_summary"] is not None
            assert "10-mark numericals and C code" in body["reference_style_summary"]
            assert "University end-sem style" in body["reference_style_summary"]

            ws_id = body["workspace_id"]
            list_resp = await client.get("/api/workspaces", headers=headers)
            assert list_resp.status_code == 200
            assert list_resp.json()["workspaces"][0]["reference_filename"] == "dsa_pyq_2025.pdf"

            graph_resp = await client.get(f"/api/workspaces/{ws_id}/graph", headers=headers)
            assert graph_resp.status_code == 200
            graph_body = graph_resp.json()
            assert graph_body["reference_filename"] == "dsa_pyq_2025.pdf"
            assert "Derive, Compare, Trace, Write a program" in graph_body["reference_style_summary"]

        analyze_calls = [c for c in llm.calls if c["prompt_name"] == "analyze_reference_paper"]
        assert len(analyze_calls) == 1
        assert analyze_calls[0]["context"]["focus_hint"] == "10-mark numericals and C code"

        pack_calls = [
            c
            for c in llm.calls
            if c["prompt_name"] in ("generate_study_pack", "generate_study_pack_syllabus")
        ]
        assert pack_calls
        injected = pack_calls[0]["context"]["reference_style_summary"]
        assert "University end-sem style" in injected
        assert "10-mark numericals and C code" in injected
    finally:
        await engine.dispose()


async def test_ingest_rejects_non_pdf_reference_file(test_settings) -> None:
    """Uploading a non-PDF file in reference_file should return 415 Unsupported Media Type."""
    engine = _make_shared_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    llm = _PyqFakeLLM(test_settings)
    try:
        async with session_factory() as s:
            _user, headers = await create_test_user_and_headers(s, test_settings)

        app = _build_test_app(session_factory, test_settings, llm)
        pdf = build_pdf_bytes(["Sample syllabus content with enough words for valid PDF checks."])
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            resp = await client.post(
                "/api/workspaces/ingest",
                files={
                    "file": ("syllabus.pdf", pdf, "application/pdf"),
                    "reference_file": ("pyq.txt", b"plain text", "text/plain"),
                },
                headers=headers,
            )
            assert resp.status_code == 415
    finally:
        await engine.dispose()


async def test_analyze_reference_paper_uses_vision_fallback_for_scanned_pdf(test_settings) -> None:
    """Scanned/image-only reference PDFs should fall back to Gemini multimodal extraction."""
    scanned_pdf = build_pdf_bytes([""])
    llm = _PyqFakeLLM(
        test_settings,
        vision_pages=[
            ExtractedPdfPage(
                page_number=1,
                text="Part A (2M): Define deadlock. Part B (10M): Derive Banker's safety algorithm trace.",
            )
        ],
    )
    ref_name, summary = await analyze_reference_paper_style(
        settings=test_settings,
        llm_provider=llm,
        reference_pdf_bytes=scanned_pdf,
        reference_filename="scanned_pyq.pdf",
        question_focus_hint=None,
    )
    assert ref_name == "scanned_pyq.pdf"
    assert summary is not None
    assert len(llm.vision_calls) == 1
    assert llm.vision_calls[0]["prompt_name"] == "extract_pdf_text"
    assert "University end-sem style" in summary


async def test_remediation_prompt_receives_reference_style_summary(test_settings) -> None:
    """generate_remediation_question_task should inject workspace.reference_style_summary."""
    engine = _make_shared_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    llm = _PyqFakeLLM(test_settings)
    try:
        async with session_factory() as s:
            user, _headers = await create_test_user_and_headers(s, test_settings)
            ws = Workspace(
                owner_id=user.id,
                title="OS",
                source_filename="os.pdf",
                source_mode="notes",
                reference_filename="os_pyq.pdf",
                reference_style_summary="Focus on 10-mark scheduling numericals and Gantt traces.",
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
            chunk = SourceChunk(
                workspace_id=ws.id,
                chunk_index=0,
                page_range="p. 1",
                content_text="Circular queue uses modulo arithmetic to wrap indices.",
            )
            node = ConceptNode(
                workspace_id=ws.id,
                concept_key="circular_queue",
                name="Circular Queue",
                description="Wrap-around FIFO queue.",
                pack_status="ready",
            )
            node.source_chunks = [chunk]
            s.add_all([chunk, node])
            await s.commit()
            ws_id, node_id, user_id_str = ws.id, node.id, str(user.id)

        await generate_remediation_question_task(
            session_factory=session_factory,
            llm_provider=llm,
            settings=test_settings,
            workspace_id=ws_id,
            node_id=node_id,
            user_id=user_id_str,
            question_type="mcq",
            missed_question_text="What indicates full circular queue?",
            user_answer="rear == front",
            missing_keywords=["modulo wrap-around"],
        )

        rem_calls = [c for c in llm.calls if c["prompt_name"] == "generate_remediation_question"]
        assert len(rem_calls) == 1
        assert (
            rem_calls[0]["context"]["reference_style_summary"]
            == "Focus on 10-mark scheduling numericals and Gantt traces."
        )
    finally:
        await engine.dispose()


async def test_generate_more_deduplicates_and_updates_counts() -> None:
    """POST /generate-more should pass existing stems, filter exact/near duplicates, and persist new rows."""
    settings = make_test_settings(max_generate_more_count=5)
    engine = _make_shared_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    existing_stem = "What condition indicates a full circular queue of size N?"
    llm = _PyqFakeLLM(
        settings,
        more_questions=[
            # Exact duplicate of existing question -> must be skipped
            GeneratedQuestionPayload(
                question_type="mcq",
                question_text="What condition indicates a full circular queue of size N",
                options=["A", "B", "C", "D"],
                correct_answer="A",
                source_page_range="p. 1",
                micro_explanation="Duplicate.",
            ),
            # Near duplicate -> must be skipped
            GeneratedQuestionPayload(
                question_type="mcq",
                question_text="What condition indicates a full circular queue of size N??",
                options=["A", "B", "C", "D"],
                correct_answer="A",
                source_page_range="p. 1",
                micro_explanation="Near duplicate.",
            ),
            # Genuine new question #1
            GeneratedQuestionPayload(
                question_type="mcq",
                question_text="Which pointer update dequeues an element from a circular queue?",
                options=[
                    "front = (front + 1) % capacity",
                    "rear = (rear + 1) % capacity",
                    "front = front - 1",
                    "rear = 0",
                ],
                correct_answer="front = (front + 1) % capacity",
                source_page_range="p. 2",
                micro_explanation="Dequeue advances front circularly using modulo.",
            ),
            # Genuine new question #2
            GeneratedQuestionPayload(
                question_type="mcq",
                question_text="Why does a circular queue avoid the false overflow of a linear array queue?",
                options=[
                    "It reuses emptied slots at the beginning of the array",
                    "It automatically doubles array memory on every push",
                    "It sorts items before removing the minimum key",
                    "It stores elements inside a balanced binary tree",
                ],
                correct_answer="It reuses emptied slots at the beginning of the array",
                source_page_range="p. 2",
                micro_explanation="Wrap-around lets rear cycle into freed front slots.",
            ),
        ],
    )

    try:
        async with session_factory() as s:
            user, headers = await create_test_user_and_headers(s, settings)
            ws = Workspace(
                owner_id=user.id,
                title="DSA",
                source_filename="dsa.pdf",
                source_mode="syllabus",
                reference_filename="dsa_pyq.pdf",
                reference_style_summary="Prefer clear conceptual MCQs.",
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
            chunk = SourceChunk(
                workspace_id=ws.id,
                chunk_index=0,
                page_range="p. 1",
                content_text="Unit 2: Circular queue operations.",
            )
            node = ConceptNode(
                workspace_id=ws.id,
                concept_key="circular_queue",
                name="Circular Queue",
                description="FIFO queue using modulo wrap-around.",
                pack_status="ready",
            )
            node.source_chunks = [chunk]
            s.add_all([chunk, node])
            await s.flush()
            s.add(
                DiagnosticQuestion(
                    workspace_id=ws.id,
                    node_id=node.id,
                    user_id=str(user.id),
                    question_type="mcq",
                    question_text=existing_stem,
                    options=["A", "B", "C", "D"],
                    correct_answer="A",
                    micro_explanation="Existing question.",
                )
            )
            await s.commit()
            ws_id, node_id = ws.id, node.id

        app = _build_test_app(session_factory, settings, llm)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            resp = await client.post(
                f"/api/workspaces/{ws_id}/nodes/{node_id}/generate-more",
                json={"question_type": "mcq", "count": 3, "focus_hint": "Wrap-around edge cases"},
                headers=headers,
            )
            assert resp.status_code == 200
            body = resp.json()
            assert body["generated_count"] == 2
            assert body["skipped_duplicates"] == 2
            assert body["total_count_for_format"] == 3
            assert body["total_node_questions"] == 3
            assert len(body["questions"]) == 2

            # Syllabus mode MUST strip fabricated page ranges & never leak MCQ correct_answer
            for q in body["questions"]:
                assert q["source_page_range"] is None
                assert "correct_answer" not in q

        gen_calls = [c for c in llm.calls if c["prompt_name"] == "generate_more_questions"]
        assert len(gen_calls) == 1
        ctx = gen_calls[0]["context"]
        assert existing_stem in ctx["existing_questions"]
        assert ctx["source_mode"] == "syllabus"
        assert ctx["reference_style_summary"] == "Prefer clear conceptual MCQs."
        assert ctx["focus_hint"] == "Wrap-around edge cases"

        async with session_factory() as s:
            rows = (
                await s.execute(
                    select(DiagnosticQuestion).where(
                        DiagnosticQuestion.workspace_id == UUID(str(ws_id)),
                        DiagnosticQuestion.node_id == UUID(str(node_id)),
                    )
                )
            ).scalars().all()
            assert len(rows) == 3
    finally:
        await engine.dispose()


async def test_generate_more_enforces_max_count_cap_and_ownership() -> None:
    """POST /generate-more should reject count > MAX_GENERATE_MORE_COUNT (422) and non-owners (404)."""
    settings = make_test_settings(max_generate_more_count=4)
    engine = _make_shared_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    llm = _PyqFakeLLM(settings)
    try:
        async with session_factory() as s:
            owner, owner_headers = await create_test_user_and_headers(
                s, settings, email="owner@example.com"
            )
            _other, other_headers = await create_test_user_and_headers(
                s, settings, email="other@example.com"
            )
            ws = Workspace(
                owner_id=owner.id,
                title="OS",
                source_filename="os.pdf",
                source_mode="notes",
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
            node = ConceptNode(
                workspace_id=ws.id,
                concept_key="deadlock",
                name="Deadlock",
                description="Coffman conditions.",
                pack_status="ready",
            )
            s.add(node)
            await s.commit()
            ws_id, node_id = ws.id, node.id

        app = _build_test_app(session_factory, settings, llm)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            cap_resp = await client.post(
                f"/api/workspaces/{ws_id}/nodes/{node_id}/generate-more",
                json={"question_type": "mcq", "count": 5},
                headers=owner_headers,
            )
            assert cap_resp.status_code == 422
            assert "4" in cap_resp.json()["detail"]

            unauth_resp = await client.post(
                f"/api/workspaces/{ws_id}/nodes/{node_id}/generate-more",
                json={"question_type": "mcq", "count": 2},
                headers=other_headers,
            )
            assert unauth_resp.status_code == 404
    finally:
        await engine.dispose()


def test_shuffle_mcq_options_preserves_correct_answer() -> None:
    """Shuffling MCQ options should keep all items and keep correct_answer present."""
    options = ["Opt A", "Opt B", "Opt C", "Opt D"]
    shuffled, correct = _shuffle_mcq_options(options, "Opt C", rng=random.Random(42))
    assert sorted(shuffled) == sorted(options)
    assert correct == "Opt C"
    assert correct in shuffled
    assert shuffled != options
