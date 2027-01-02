"""Offline tests for Dual-Mode PDF ingestion (scanned PDF vision fallback & syllabus mode)."""

import json
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
from uuid import UUID

from google.genai import errors as genai_errors
import httpx
import pytest
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api.routes.workspaces import get_llm_dependency, get_workspaces_session_factory
from app.core.config import get_settings
from app.core.database import get_db_session
from app.core.llm import (
    GeminiProvider,
    LLMError,
    LLMRateLimitError,
    LLMProvider,
    OllamaProvider,
    load_prompt,
)
from app.main import create_app
from app.models import Base
from app.models.diagnostic_question import DiagnosticQuestion
from app.schemas.diagnostic import GeneratedQuestionPayload, StudyPackPayload
from app.schemas.graph import (
    ConceptNodePayload,
    ExtractedPdfDocumentPayload,
    ExtractedPdfPage,
    PrerequisiteEdgePayload,
    SyllabusGraphPayload,
)
from app.services.graph_builder import (
    ExtractedChunk,
    SyllabusExtractionError,
    classify_source_mode,
    extract_source_chunks_with_fallback,
)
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


def _make_api_error(code: int, message: str = "rate limited") -> genai_errors.APIError:
    return genai_errors.APIError(
        code=code,
        response_json={"error": {"message": message, "status": "RESOURCE_EXHAUSTED"}},
    )


def test_dual_mode_config_defaults_and_prompts_exist(test_settings) -> None:
    """Dual-mode settings should expose sensible defaults and all required prompt files."""
    assert test_settings.min_text_extract_chars == 120
    assert test_settings.max_vision_pdf_pages == 25
    assert test_settings.max_vision_pdf_mb == 15
    assert test_settings.syllabus_max_words == 1500
    assert test_settings.syllabus_min_headings == 2
    assert test_settings.syllabus_min_outline_lines == 4

    for prompt_name, ctx in [
        ("extract_pdf_text", {"filename": "scan.pdf", "page_count": 2}),
        ("extract_graph_syllabus", {"title_hint": "CS201", "syllabus_text": "Module 1"}),
        (
            "generate_study_pack_syllabus",
            {
                "module_hint": "Module 1",
                "concept_key": "stacks",
                "concept_name": "Stacks",
                "concept_description": "LIFO operations and applications.",
                "prerequisite_context": "None",
                "requested_formats": "mcq, short_answer",
                "difficulty_level": "auto",
                "reference_style_summary": "None provided.",
                "do_not_repeat": "None yet.",
                "max_questions_safety_cap": 20,
                "mcq_option_count": 4,
                "source_chunks_text": "Module 1: Stacks",
            },
        ),
    ]:
        rendered = load_prompt(test_settings.prompts_dir, prompt_name, ctx)
        assert rendered.strip()
        assert "{{" not in rendered

    # Verify both study-pack prompts include conditional code-block rules and non-coding safeguard
    for study_prompt, extra_ctx in [
        ("generate_study_pack", {}),
        ("generate_study_pack_syllabus", {"module_hint": "Module 1"}),
    ]:
        rendered_study = load_prompt(
            test_settings.prompts_dir,
            study_prompt,
            {
                "concept_key": "binary_search",
                "concept_name": "Binary Search",
                "concept_description": "Divide-and-conquer search on sorted arrays.",
                "prerequisite_context": "Arrays",
                "requested_formats": "mcq, applied",
                "difficulty_level": "auto",
                "reference_style_summary": "None provided.",
                "do_not_repeat": "None yet.",
                "max_questions_safety_cap": 20,
                "mcq_option_count": 4,
                "source_chunks_text": "Binary search splits a sorted array in half.",
                **extra_ctx,
            },
        )
        assert "Time & Space Complexity" in rendered_study
        assert "Sample Input / Output" in rendered_study
        assert "non-programming / pure theory" in rendered_study
        assert "{{" not in rendered_study


def test_classify_source_mode_distinguishes_syllabus_and_notes(test_settings) -> None:
    """Heuristic classifier should detect bullet/CSV/outline syllabi vs lecture-note prose."""
    bullet_syllabus = [
        ExtractedChunk(
            chunk_index=0,
            page_range="p. 1",
            module_hint="Module 1: Linear Data Structures",
            content_text="\n".join(
                [
                    "CS201 Data Structures Syllabus",
                    "Module 1: Linear Data Structures",
                    "- Arrays and dynamic resizing",
                    "- Singly and doubly linked lists",
                    "- Stacks and LIFO applications",
                    "- Queues, circular queues, deque",
                    "Module 2: Trees and Graphs",
                    "- Binary search trees and traversals",
                    "- AVL rotations and balancing",
                    "- BFS and DFS graph algorithms",
                ]
            ),
        )
    ]
    assert classify_source_mode(bullet_syllabus, test_settings, page_count=1) == "syllabus"

    csv_syllabus = [
        ExtractedChunk(
            chunk_index=0,
            page_range="p. 1",
            module_hint="Module I: Linear Algebra",
            content_text="\n".join(
                [
                    "Module I: Linear Algebra",
                    "Vectors, Matrices, Eigenvalues, Eigenvectors, Cayley-Hamilton theorem, Diagonalization.",
                    "Module II: Differential Calculus",
                    "Partial differentiation, Euler's theorem, Taylor's series, Maxima and minima, Jacobians.",
                    "Module III: Integral Calculus",
                    "Double integrals, Triple integrals, Change of order, Beta and Gamma functions.",
                ]
            ),
        )
    ]
    assert classify_source_mode(csv_syllabus, test_settings, page_count=1) == "syllabus"

    compact_outline = [
        ExtractedChunk(
            chunk_index=0,
            page_range="p. 1",
            module_hint="Module 1: Linear Algebra",
            content_text="\n".join(
                [
                    "Course Syllabus",
                    "Module 1: Linear Algebra",
                    "Vector spaces and linear independence",
                    "Module 2: Calculus",
                    "Partial derivatives and gradients",
                    "Module 3: Probability",
                    "Bayes theorem and distributions",
                ]
            ),
        )
    ]
    assert classify_source_mode(compact_outline, test_settings, page_count=1) == "syllabus"

    # Full prose lecture notes must stay in 'notes' mode
    prose_notes = [
        ExtractedChunk(
            chunk_index=0,
            page_range="pp. 1-2",
            module_hint="Chapter 1: Stacks",
            content_text="\n".join(
                [
                    "Chapter 1: Stacks",
                    "A stack is an abstract data type that operates strictly according to the Last-In, First-Out principle.",
                    "When a new element is pushed onto the stack, the top pointer increments and stores the element in constant time.",
                    "When an element is popped from the stack, the value at the top index is returned and the pointer decrements by one.",
                    "If the stack is implemented with a fixed-size array and reaches capacity, attempting another push causes an overflow error.",
                    "Conversely, attempting to pop from an empty stack where the top index equals minus one triggers an underflow condition.",
                ]
                * 10
            ),
        )
    ]
    assert classify_source_mode(prose_notes, test_settings, page_count=2) == "notes"


async def test_gemini_extract_text_from_pdf_bytes_uses_part_from_bytes_and_retries() -> None:
    """GeminiProvider should send application/pdf Part.from_bytes, retry 429, and validate JSON."""
    settings = make_test_settings(
        llm_max_retries=2,
        llm_backoff_base_seconds=0.05,
        llm_backoff_max_seconds=0.2,
    )
    sleep_calls: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleep_calls.append(delay)

    valid_json = json.dumps(
        {
            "pages": [
                {"page_number": 1, "text": "Module 1: Algebra\n- Vectors\n- Matrices"},
            ]
        }
    )
    mock_generate = AsyncMock(
        side_effect=[
            _make_api_error(429),
            SimpleNamespace(text=valid_json),
        ]
    )
    fake_client = SimpleNamespace(
        aio=SimpleNamespace(models=SimpleNamespace(generate_content=mock_generate))
    )
    provider = GeminiProvider(settings=settings, client=fake_client, sleep_fn=fake_sleep)
    pdf_bytes = build_pdf_bytes([""])

    parsed = await provider.extract_text_from_pdf_bytes(
        pdf_bytes=pdf_bytes,
        prompt_name="extract_pdf_text",
        context={"filename": "scan.pdf", "page_count": 1},
        response_model=ExtractedPdfDocumentPayload,
    )
    assert len(parsed.pages) == 1
    assert parsed.pages[0].page_number == 1
    assert "Module 1: Algebra" in parsed.pages[0].text
    assert mock_generate.await_count == 2
    assert len(sleep_calls) == 1

    contents = mock_generate.await_args.kwargs["contents"]
    pdf_part = contents[0]
    assert pdf_part.inline_data is not None
    assert pdf_part.inline_data.mime_type == "application/pdf"
    assert pdf_part.inline_data.data == pdf_bytes

    # Exhausting 429 retries raises LLMRateLimitError
    always_429 = AsyncMock(side_effect=_make_api_error(429))
    client_429 = SimpleNamespace(
        aio=SimpleNamespace(models=SimpleNamespace(generate_content=always_429))
    )
    provider_429 = GeminiProvider(settings=settings, client=client_429, sleep_fn=fake_sleep)
    with pytest.raises(LLMRateLimitError):
        await provider_429.extract_text_from_pdf_bytes(
            pdf_bytes=pdf_bytes,
            prompt_name="extract_pdf_text",
            context={"filename": "scan.pdf", "page_count": 1},
            response_model=ExtractedPdfDocumentPayload,
        )

    # Ollama raises a clear unsupported error
    ollama = OllamaProvider(settings=make_test_settings(llm_provider="ollama"))
    with pytest.raises(LLMError, match="Gemini multimodal"):
        await ollama.extract_text_from_pdf_bytes(
            pdf_bytes=pdf_bytes,
            prompt_name="extract_pdf_text",
            context={"filename": "scan.pdf", "page_count": 1},
            response_model=ExtractedPdfDocumentPayload,
        )


class _DualModeFakeLLM(LLMProvider):
    """Fake LLM tracking vision fallback, graph extraction, and study pack prompts."""

    def __init__(
        self,
        settings,
        vision_pages: list[ExtractedPdfPage] | None = None,
        graph_payload: SyllabusGraphPayload | None = None,
    ) -> None:
        super().__init__(settings)
        self.vision_pages = vision_pages
        self.graph_payload = graph_payload
        self.vision_calls: int = 0
        self.calls: list[dict[str, Any]] = []

    async def extract_text_from_pdf_bytes(
        self,
        pdf_bytes: bytes,
        prompt_name: str,
        context: dict[str, Any],
        response_model,
    ):
        self.vision_calls += 1
        assert prompt_name == "extract_pdf_text"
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
        self.calls.append({"prompt_name": prompt_name, "context": context, "temperature": temperature})
        if prompt_name in ("extract_graph", "extract_graph_syllabus"):
            assert self.graph_payload is not None
            return response_model.model_validate(self.graph_payload.model_dump())
        if prompt_name in ("generate_study_pack", "generate_study_pack_syllabus"):
            # Deliberately return a fake page range to verify syllabus mode strips it!
            pack = StudyPackPayload(
                notes_markdown=f"**Covers:** {context['concept_name']}\n\n### Core Idea\nExam-ready guide.",
                questions=[
                    GeneratedQuestionPayload(
                        question_type="mcq",
                        question_text=f"Question for {context['concept_name']}?",
                        options=["A1", "B2", "C3", "D4"],
                        correct_answer="B2",
                        source_page_range="p. 99",
                        micro_explanation="Explains the core concept clearly.",
                    ),
                    GeneratedQuestionPayload(
                        question_type="applied",
                        question_text=f"Calculate output for {context['concept_name']}.",
                        correct_answer="42",
                        accepted_answers=["42"],
                        required_keywords=["formula", "42"],
                        model_answer="Apply formula to get 42.",
                        source_page_range="pp. 4-5",
                        micro_explanation="Step-by-step numerical application.",
                    ),
                ],
            )
            return response_model.model_validate(pack.model_dump())
        raise AssertionError(f"Unexpected prompt_name: {prompt_name}")


async def test_scanned_pdf_fallback_guards_and_empty_error(test_settings) -> None:
    """Verify scanned fallback succeeds, empty-both fails, and page/MB guards enforce limits."""
    blank_1p = build_pdf_bytes([""])
    blank_3p = build_pdf_bytes(["", "", ""])

    # 1. Both PyMuPDF and Gemini yield nothing -> clear error message
    empty_llm = _DualModeFakeLLM(test_settings, vision_pages=[])
    with pytest.raises(SyllabusExtractionError, match="no extractable words or topics"):
        await extract_source_chunks_with_fallback(
            pdf_bytes=blank_1p,
            filename="blank.pdf",
            settings=test_settings,
            llm_provider=empty_llm,
        )
    assert empty_llm.vision_calls == 1

    # 2. Page limit guard blocks oversized scanned PDF before calling Gemini
    page_limited_settings = test_settings.model_copy(update={"max_vision_pdf_pages": 2})
    guard_llm = _DualModeFakeLLM(test_settings, vision_pages=[ExtractedPdfPage(page_number=1, text="Hello")])
    with pytest.raises(SyllabusExtractionError, match="2-page limit"):
        await extract_source_chunks_with_fallback(
            pdf_bytes=blank_3p,
            filename="too_many_pages.pdf",
            settings=page_limited_settings,
            llm_provider=guard_llm,
        )
    assert guard_llm.vision_calls == 0

    # 3. MB limit guard blocks oversized scanned PDF before calling Gemini
    mb_limited_settings = test_settings.model_copy(update={"max_vision_pdf_mb": 1})
    oversized_blank = blank_1p + b" " * (1_048_576 + 10)
    with pytest.raises(SyllabusExtractionError, match="1 MB limit"):
        await extract_source_chunks_with_fallback(
            pdf_bytes=oversized_blank,
            filename="huge_scan.pdf",
            settings=mb_limited_settings,
            llm_provider=guard_llm,
        )
    assert guard_llm.vision_calls == 0

    # 4. Valid scanned PDF triggers Gemini fallback and returns extracted chunks
    scan_llm = _DualModeFakeLLM(
        test_settings,
        vision_pages=[
            ExtractedPdfPage(
                page_number=1,
                text="Module 1: Operating Systems\n- Processes and threads\n- CPU scheduling",
            )
        ],
    )
    chunks, page_count, used_vision = await extract_source_chunks_with_fallback(
        pdf_bytes=blank_1p,
        filename="scanned_syllabus.pdf",
        settings=test_settings,
        llm_provider=scan_llm,
    )
    assert used_vision is True
    assert page_count == 1
    assert scan_llm.vision_calls == 1
    assert "CPU scheduling" in chunks[0].content_text


async def test_dual_mode_scanned_syllabus_end_to_end_and_notes_preserved(test_settings) -> None:
    """Scanned syllabus PDF uses syllabus prompts & omits fake page citations; notes mode stays intact."""
    engine = _make_shared_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    syllabus_graph = SyllabusGraphPayload(
        title="Data Structures Syllabus",
        nodes=[
            ConceptNodePayload(
                concept_key="arrays_and_lists",
                name="Arrays and Linked Lists",
                description="Arrays, dynamic resizing, singly and doubly linked lists.",
                module_hint="Module 1: Linear Structures",
                source_chunk_indices=[0],
            ),
            ConceptNodePayload(
                concept_key="stacks_and_queues",
                name="Stacks and Queues",
                description="LIFO stacks, FIFO queues, circular queues.",
                module_hint="Module 1: Linear Structures",
                source_chunk_indices=[0],
            ),
        ],
        edges=[
            PrerequisiteEdgePayload(
                source_key="arrays_and_lists",
                target_key="stacks_and_queues",
                weight=0.8,
                rationale="Stacks and queues build on linear storage.",
            )
        ],
    )
    scanned_text = "\n".join(
        [
            "CS201 Data Structures Syllabus",
            "Module 1: Linear Structures",
            "- Arrays and dynamic resizing",
            "- Singly and doubly linked lists",
            "- Stacks and LIFO applications",
            "- Queues, circular queues, deque",
            "Module 2: Non-Linear Structures",
            "- Binary search trees and traversals",
            "- AVL rotations and balancing",
        ]
    )
    fake_llm = _DualModeFakeLLM(
        test_settings,
        vision_pages=[ExtractedPdfPage(page_number=1, text=scanned_text)],
        graph_payload=syllabus_graph,
    )

    try:
        async with session_factory() as seed_session:
            _, headers_a = await create_test_user_and_headers(
                seed_session, test_settings, email="syl-a@example.com"
            )
            _, headers_b = await create_test_user_and_headers(
                seed_session, test_settings, email="syl-b@example.com"
            )

        app = _build_test_app(session_factory, test_settings, fake_llm)
        scanned_pdf = build_pdf_bytes([""])
        notes_pdf = build_pdf_bytes(
            [
                "\n".join(
                    [
                        "Chapter 1: Linear Structures",
                        "An array stores homogeneous elements in contiguous memory locations allowing constant-time indexed access.",
                        "Because contiguous memory must be allocated in advance, resizing a dynamic array requires allocating a larger buffer and copying existing elements.",
                        "A linked list stores each element inside a heap-allocated node that keeps a pointer reference to the next node in sequence.",
                    ]
                    * 4
                )
            ]
        )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            # --- Scanned syllabus PDF upload ---
            syl_resp = await client.post(
                "/api/workspaces/ingest",
                files={"file": ("cs201_scanned.pdf", scanned_pdf, "application/pdf")},
                data={"question_types_json": '["mcq","applied"]'},
                headers=headers_a,
            )
            assert syl_resp.status_code == 202
            syl_data = syl_resp.json()
            assert syl_data["source_mode"] == "syllabus"
            syl_ws_id = syl_data["workspace_id"]
            assert fake_llm.vision_calls == 1

            # Verify syllabus prompts were selected
            prompt_names = [c["prompt_name"] for c in fake_llm.calls]
            assert "extract_graph_syllabus" in prompt_names
            assert "generate_study_pack_syllabus" in prompt_names
            assert "extract_graph" not in prompt_names
            assert "generate_study_pack" not in prompt_names

            # Ingest status, list, and graph all expose source_mode='syllabus'
            st = (
                await client.get(f"/api/workspaces/{syl_ws_id}/ingest-status", headers=headers_a)
            ).json()
            assert st["source_mode"] == "syllabus"
            assert st["ingest_status"] == "completed"

            ws_list = (await client.get("/api/workspaces", headers=headers_a)).json()["workspaces"]
            assert ws_list[0]["source_mode"] == "syllabus"

            syl_graph = (
                await client.get(f"/api/workspaces/{syl_ws_id}/graph", headers=headers_a)
            ).json()
            assert syl_graph["source_mode"] == "syllabus"
            assert all(n["source_page_ranges"] == [] for n in syl_graph["nodes"])

            # Verify ZERO fake PDF page citations were stored in DiagnosticQuestion rows
            async with session_factory() as check_session:
                q_rows = (
                    await check_session.execute(
                        select(DiagnosticQuestion).where(
                            DiagnosticQuestion.workspace_id == UUID(syl_ws_id)
                        )
                    )
                ).scalars().all()
                assert len(q_rows) == 4
                assert all(q.source_page_range is None for q in q_rows)

            # Canonical clone preserves source_mode='syllabus' with 0 extra LLM calls
            await client.patch(
                f"/api/workspaces/{syl_ws_id}/settings",
                json={"is_public": True},
                headers=headers_a,
            )
            calls_before_clone = len(fake_llm.calls)
            clone_resp = await client.post(
                "/api/workspaces/ingest",
                files={"file": ("cs201_copy.pdf", scanned_pdf, "application/pdf")},
                headers=headers_b,
            )
            assert clone_resp.status_code == 200
            assert clone_resp.json()["reused_existing"] is True
            assert clone_resp.json()["source_mode"] == "syllabus"
            assert len(fake_llm.calls) == calls_before_clone
            assert fake_llm.vision_calls == 1

            # --- Full lecture notes PDF stays in 'notes' mode with page ranges ---
            fake_llm.calls.clear()
            notes_resp = await client.post(
                "/api/workspaces/ingest",
                files={"file": ("lecture_notes.pdf", notes_pdf, "application/pdf")},
                data={"question_types_json": '["mcq","applied"]'},
                headers=headers_a,
            )
            assert notes_resp.status_code == 202
            assert notes_resp.json()["source_mode"] == "notes"
            notes_ws_id = notes_resp.json()["workspace_id"]
            assert fake_llm.vision_calls == 1  # vision fallback NOT called for rich text PDF

            notes_prompts = [c["prompt_name"] for c in fake_llm.calls]
            assert "extract_graph" in notes_prompts
            assert "generate_study_pack" in notes_prompts
            assert "extract_graph_syllabus" not in notes_prompts
            assert "generate_study_pack_syllabus" not in notes_prompts

            notes_graph = (
                await client.get(f"/api/workspaces/{notes_ws_id}/graph", headers=headers_a)
            ).json()
            assert notes_graph["source_mode"] == "notes"
            assert all(n["source_page_ranges"] == ["p. 1"] for n in notes_graph["nodes"])
    finally:
        await engine.dispose()
