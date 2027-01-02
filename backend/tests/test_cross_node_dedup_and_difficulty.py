"""Offline tests for workspace-wide question dedup, chunk scoping, and difficulty_level."""

import importlib.util
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
import pytest
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api.routes.diagnostic import get_session_factory_dependency
from app.api.routes.workspaces import get_llm_dependency, get_workspaces_session_factory
from app.core.config import get_settings
from app.core.database import get_db_session
from app.core.llm import LLMProvider, load_prompt
from app.main import create_app
from app.models import Base
from app.models.concept_node import ConceptNode
from app.models.diagnostic_question import DiagnosticQuestion
from app.models.source_chunk import SourceChunk
from app.models.workspace import Workspace
from app.schemas.diagnostic import (
    DiagnosticNextRequest,
    FormatQuestionsPayload,
    GeneratedQuestionPayload,
    StudyPackPayload,
)
from app.schemas.graph import ConceptNodePayload, SyllabusGraphPayload
from app.services.diagnostic import (
    generate_next_diagnostic,
    generate_remediation_question_task,
    prefetch_diagnostic_questions,
)
from app.services.graph_builder import _rescope_overused_intro_chunks
from app.services.study_pack import (
    build_single_concept_study_pack,
    fetch_workspace_question_stems,
    is_duplicate_question_stem,
    resolve_scoped_chunks_for_node,
)
from tests.conftest import build_pdf_bytes, create_test_user_and_headers, make_test_settings


def _make_engine():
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


def _build_app(session_factory, test_settings, llm_provider: LLMProvider):
    app = create_app(settings_override=test_settings)

    async def _override_db():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_workspaces_session_factory] = lambda: session_factory
    app.dependency_overrides[get_session_factory_dependency] = lambda: session_factory
    app.dependency_overrides[get_settings] = lambda: test_settings
    app.dependency_overrides[get_llm_dependency] = lambda: llm_provider
    return app


def test_migration_0010_chains_from_0009() -> None:
    """Verify 0010_workspace_difficulty_level revises 0009_reference_paper_solutions cleanly."""
    migration_path = (
        Path(__file__).resolve().parent.parent
        / "alembic"
        / "versions"
        / "0010_workspace_difficulty_level.py"
    )
    assert migration_path.is_file()
    spec = importlib.util.spec_from_file_location("mig_0010", migration_path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.revision == "0010_workspace_difficulty_level"
    assert module.down_revision == "0009_reference_paper_solutions"
    assert callable(module.upgrade)
    assert callable(module.downgrade)


def test_dedup_and_difficulty_config_defaults() -> None:
    """QUESTION_DEDUP_THRESHOLD and DEFAULT_DIFFICULTY_LEVEL are configurable in Settings."""
    defaults = make_test_settings()
    assert defaults.question_dedup_threshold == 0.72
    assert defaults.default_difficulty_level == "auto"

    custom = make_test_settings(question_dedup_threshold=0.65, default_difficulty_level="basic")
    assert custom.question_dedup_threshold == 0.65
    assert custom.default_difficulty_level == "basic"


def test_is_duplicate_question_stem_overlap_and_threshold() -> None:
    """Normalized stem dedup strips case/punctuation and catches token-overlap paraphrases."""
    existing = [
        "Which river valley housed the Harappan civilization?",
        "How does circular queue wrap-around prevent false overflow?",
    ]
    # Exact match ignoring case & punctuation
    assert is_duplicate_question_stem(
        "which river valley housed the harappan civilization",
        existing,
        threshold=0.72,
    )
    # Token-overlap paraphrase (high Jaccard after stopword removal & light stemming)
    assert is_duplicate_question_stem(
        "How do circular queue wrap-around rules prevent false overflow?",
        existing,
        threshold=0.72,
    )
    # Distinct question about same topic must NOT be dropped
    assert not is_duplicate_question_stem(
        "Why did Harappan cities build covered brick drainage channels?",
        existing,
        threshold=0.72,
    )


def test_all_updated_prompts_render_difficulty_and_do_not_repeat(test_settings) -> None:
    """All four question-generation prompts + remediation substitute difficulty_level & do_not_repeat."""
    prompts_dir = test_settings.prompts_dir
    base_ctx = {
        "concept_key": "indus_cities",
        "concept_name": "Indus Valley Cities",
        "concept_description": "Planned towns with grid roads and drains.",
        "module_hint": "Chapter 3: Earliest Cities",
        "prerequisite_context": "None.",
        "requested_formats": "mcq, short_answer",
        "target_question_type": "mcq",
        "requested_count": 2,
        "mcq_option_count": 4,
        "source_mode": "notes",
        "difficulty_level": "basic",
        "reference_style_summary": "None provided.",
        "focus_hint": "None provided.",
        "existing_questions": "- What is the Great Bath?",
        "previous_questions": "- What is the Great Bath?",
        "do_not_repeat": "- What is the Great Bath?",
        "missed_question_text": "Where was the Great Bath found?",
        "user_answer": "Lothal",
        "missing_keywords": "Mohenjo-daro",
        "root_gap_context": "Check basic recall.",
        "max_questions_safety_cap": 25,
        "source_chunks_text": "[Chunk 0 | p. 1]\nHarappan towns had citadel and lower town.",
    }
    for name in (
        "generate_study_pack",
        "generate_study_pack_syllabus",
        "generate_question",
        "generate_more_questions",
        "generate_remediation_question",
    ):
        rendered = load_prompt(prompts_dir, name, base_ctx)
        assert "basic" in rendered
        assert "What is the Great Bath?" in rendered
        assert "{{difficulty_level}}" not in rendered
        assert "{{do_not_repeat}}" not in rendered


def test_rescope_overused_intro_chunks_and_resolve_scoped_chunks() -> None:
    """Nodes should pull their own distinct topic chunks instead of collapsing onto intro chunk 0."""
    c0 = SourceChunk(
        id=UUID("00000000-0000-0000-0000-000000000001"),
        workspace_id=UUID("10000000-0000-0000-0000-000000000000"),
        chunk_index=0,
        page_range="p. 1",
        content_text="Welcome to Social Science Class 6. Overview and table of contents for this unit.",
        module_hint="Introduction",
    )
    c1 = SourceChunk(
        id=UUID("00000000-0000-0000-0000-000000000002"),
        workspace_id=UUID("10000000-0000-0000-0000-000000000000"),
        chunk_index=1,
        page_range="pp. 2-3",
        content_text="The Harappan Great Bath and covered drainage systems show remarkable urban planning.",
        module_hint="Chapter 3: Earliest Cities",
    )
    c2 = SourceChunk(
        id=UUID("00000000-0000-0000-0000-000000000003"),
        workspace_id=UUID("10000000-0000-0000-0000-000000000000"),
        chunk_index=2,
        page_range="pp. 4-5",
        content_text="Rigveda hymns describe early Vedic society, cattle pastoralism, and assemblies like Sabha.",
        module_hint="Chapter 4: Early Books",
    )

    n1 = ConceptNode(
        id=UUID("20000000-0000-0000-0000-000000000001"),
        workspace_id=c0.workspace_id,
        concept_key="harappan_cities",
        name="Harappan Cities",
        description="Great Bath and drainage planning.",
        metadata_json={"module": "Chapter 3: Earliest Cities"},
    )
    n2 = ConceptNode(
        id=UUID("20000000-0000-0000-0000-000000000002"),
        workspace_id=c0.workspace_id,
        concept_key="rigveda_society",
        name="Rigveda Society",
        description="Hymns, pastoralism, and Sabha assemblies.",
        metadata_json={"module": "Chapter 4: Early Books"},
    )
    # Simulate LLM lazily assigning intro chunk 0 to both nodes
    n1.source_chunks = [c0]
    n2.source_chunks = [c0]

    payload = SyllabusGraphPayload(
        title="Class 6 Social Science",
        nodes=[
            ConceptNodePayload(
                concept_key="harappan_cities",
                name="Harappan Cities",
                description="Great Bath and drainage planning.",
                module_hint="Chapter 3: Earliest Cities",
                source_chunk_indices=[0],
            ),
            ConceptNodePayload(
                concept_key="rigveda_society",
                name="Rigveda Society",
                description="Hymns, pastoralism, and Sabha assemblies.",
                module_hint="Chapter 4: Early Books",
                source_chunk_indices=[0],
            ),
        ],
        edges=[],
    )

    _rescope_overused_intro_chunks(
        dag_payload=payload,
        key_to_node={"harappan_cities": n1, "rigveda_society": n2},
        all_chunks=[c0, c1, c2],
    )
    assert [c.chunk_index for c in n1.source_chunks] == [1]
    assert [c.chunk_index for c in n2.source_chunks] == [2]

    # When a node has no linked chunks, resolve_scoped_chunks_for_node picks the best match, not [c0, c1, c2]
    n3 = ConceptNode(
        id=UUID("20000000-0000-0000-0000-000000000003"),
        workspace_id=c0.workspace_id,
        concept_key="vedic_assemblies",
        name="Vedic Assemblies",
        description="Sabha and early Vedic hymns.",
        metadata_json={"module": "Chapter 4: Early Books"},
    )
    n3.source_chunks = []
    scoped = resolve_scoped_chunks_for_node(n3, [c0, c1, c2])
    assert [c.chunk_index for c in scoped] == [2]


async def test_cross_node_dedup_across_study_pack_generate_more_and_diagnostic() -> None:
    """Verify workspace-wide do_not_repeat context and automatic duplicate dropping across all flows."""
    settings = make_test_settings(
        question_dedup_threshold=0.72,
        diagnostic_prefetch_count=2,
    )
    engine = _make_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    node_a_stem = "Which river supported the growth of early Harappan cities?"

    class _CrossNodeFakeLLM(LLMProvider):
        def __init__(self, settings):
            super().__init__(settings)
            self.calls: list[dict[str, Any]] = []

        async def generate_structured(
            self,
            prompt_name: str,
            context: dict[str, Any],
            response_model,
            thinking_budget: int | None = None,
            temperature: float | None = None,
        ):
            self.calls.append({"prompt_name": prompt_name, "context": context})

            if prompt_name in ("generate_study_pack", "generate_study_pack_syllabus"):
                if context["concept_key"] == "node_a":
                    qs = [
                        GeneratedQuestionPayload(
                            question_type="mcq",
                            question_text=node_a_stem,
                            options=["Indus", "Nile", "Amazon", "Danube"],
                            correct_answer="Indus",
                            source_page_range="p. 1",
                            micro_explanation="Harappan towns grew along the Indus river.",
                        )
                    ]
                else:
                    # Node B tries to repeat Node A's stem AND paraphrase it, plus 1 fresh question
                    qs = [
                        GeneratedQuestionPayload(
                            question_type="mcq",
                            question_text="Which river supported the growth of early Harappan cities",
                            options=["Indus", "Nile", "Amazon", "Danube"],
                            correct_answer="Indus",
                            source_page_range="p. 2",
                            micro_explanation="Duplicate of Node A.",
                        ),
                        GeneratedQuestionPayload(
                            question_type="mcq",
                            question_text="Why did the Harappan cities have covered street drains?",
                            options=[
                                "To keep towns clean and carry wastewater away",
                                "To store rainwater for boat racing",
                                "To build underground roads for carts",
                                "To hide grain from traders",
                            ],
                            correct_answer="To keep towns clean and carry wastewater away",
                            source_page_range="p. 2",
                            micro_explanation="Covered brick drains kept streets hygienic.",
                        ),
                    ]
                return response_model.model_validate(
                    StudyPackPayload(notes_markdown="### Notes", questions=qs).model_dump()
                )

            if prompt_name == "generate_more_questions":
                # Returns a duplicate of NODE A's question plus one fresh question for NODE B
                batch = FormatQuestionsPayload(
                    questions=[
                        GeneratedQuestionPayload(
                            question_type="mcq",
                            question_text=node_a_stem + "?",
                            options=["Indus", "Nile", "Amazon", "Danube"],
                            correct_answer="Indus",
                            source_page_range="p. 2",
                            micro_explanation="Cross-node duplicate of Node A.",
                        ),
                        GeneratedQuestionPayload(
                            question_type="mcq",
                            question_text="Which material were Harappan seals usually carved from?",
                            options=["Steatite stone", "Plastic", "Aluminum", "Rubber"],
                            correct_answer="Steatite stone",
                            source_page_range="p. 2",
                            micro_explanation="Harappan seals were commonly carved from soft steatite.",
                        ),
                    ]
                )
                return response_model.model_validate(batch.model_dump())

            if prompt_name == "generate_question":
                return response_model.model_validate(
                    GeneratedQuestionPayload(
                        question_type="mcq",
                        question_text=node_a_stem,
                        options=["Indus", "Nile", "Amazon", "Danube"],
                        correct_answer="Indus",
                        source_page_range="p. 2",
                        micro_explanation="Duplicate during prefetch.",
                    ).model_dump()
                )

            if prompt_name == "generate_remediation_question":
                return response_model.model_validate(
                    GeneratedQuestionPayload(
                        question_type="mcq",
                        question_text=node_a_stem,
                        options=["Indus", "Nile", "Amazon", "Danube"],
                        correct_answer="Indus",
                        source_page_range="p. 2",
                        micro_explanation="Duplicate remediation.",
                    ).model_dump()
                )

            raise AssertionError(f"Unexpected prompt_name: {prompt_name}")

    llm = _CrossNodeFakeLLM(settings)

    try:
        async with session_factory() as s:
            user, headers = await create_test_user_and_headers(s, settings)
            ws = Workspace(
                owner_id=user.id,
                title="Class 6 Social Science",
                source_filename="social6.pdf",
                source_mode="notes",
                difficulty_level="basic",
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
            c0 = SourceChunk(
                workspace_id=ws.id,
                chunk_index=0,
                page_range="p. 1",
                content_text="Harappan cities grew near the Indus river.",
            )
            c1 = SourceChunk(
                workspace_id=ws.id,
                chunk_index=1,
                page_range="p. 2",
                content_text="Harappan cities had covered brick drains and steatite seals.",
            )
            node_a = ConceptNode(
                workspace_id=ws.id,
                concept_key="node_a",
                name="Indus River Geography",
                description="Harappan settlements along the Indus river.",
                pack_status="queued",
            )
            node_b = ConceptNode(
                workspace_id=ws.id,
                concept_key="node_b",
                name="Harappan Town Planning",
                description="Drains and steatite seals.",
                pack_status="queued",
            )
            node_a.source_chunks = [c0]
            node_b.source_chunks = [c1]
            s.add_all([c0, c1, node_a, node_b])
            await s.commit()
            ws_id, node_a_id, node_b_id, user_id_str = ws.id, node_a.id, node_b.id, str(user.id)

        # Build Node A then Node B
        inserted_a = await build_single_concept_study_pack(
            session_factory=session_factory,
            llm_provider=llm,
            settings=settings,
            workspace_id=ws_id,
            node_id=node_a_id,
            requested_formats=["mcq"],
        )
        assert inserted_a == 1

        inserted_b = await build_single_concept_study_pack(
            session_factory=session_factory,
            llm_provider=llm,
            settings=settings,
            workspace_id=ws_id,
            node_id=node_b_id,
            requested_formats=["mcq"],
        )
        # Duplicate of Node A MUST be dropped automatically
        assert inserted_b == 1

        pack_b_call = next(
            c
            for c in llm.calls
            if c["prompt_name"] == "generate_study_pack" and c["context"]["concept_key"] == "node_b"
        )
        assert node_a_stem in pack_b_call["context"]["do_not_repeat"]
        assert pack_b_call["context"]["difficulty_level"] == "basic"

        # /generate-more on Node B MUST see Node A's stem and drop cross-node duplicate
        app = _build_app(session_factory, settings, llm)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            resp = await client.post(
                f"/api/workspaces/{ws_id}/nodes/{node_b_id}/generate-more",
                json={"question_type": "mcq", "count": 2},
                headers=headers,
            )
            assert resp.status_code == 200
            body = resp.json()
            assert body["generated_count"] == 1
            assert body["skipped_duplicates"] == 1

        gen_more_call = next(c for c in llm.calls if c["prompt_name"] == "generate_more_questions")
        assert node_a_stem in gen_more_call["context"]["do_not_repeat"]
        assert gen_more_call["context"]["difficulty_level"] == "basic"

        # prefetch & remediation must ALSO drop duplicates of Node A and receive difficulty_level
        async with session_factory() as s:
            before_count = len(await fetch_workspace_question_stems(s, ws_id))
        assert before_count == 3

        await prefetch_diagnostic_questions(
            session_factory=session_factory,
            llm_provider=llm,
            settings=settings,
            workspace_id=ws_id,
            target_node_id=node_b_id,
            user_id=user_id_str,
            question_type="mcq",
            root_gap_context="Reinforce town planning.",
            target_unanswered_count=5,
        )
        await generate_remediation_question_task(
            session_factory=session_factory,
            llm_provider=llm,
            settings=settings,
            workspace_id=ws_id,
            node_id=node_b_id,
            user_id=user_id_str,
            question_type="mcq",
            missed_question_text="Why covered drains?",
            user_answer="boat racing",
            missing_keywords=["wastewater"],
        )

        async with session_factory() as s:
            after_rows = (
                await s.execute(
                    select(DiagnosticQuestion).where(DiagnosticQuestion.workspace_id == ws_id)
                )
            ).scalars().all()
        # Both duplicate prefetch and duplicate remediation questions were dropped
        assert len(after_rows) == 3

        prefetch_call = next(c for c in llm.calls if c["prompt_name"] == "generate_question")
        assert node_a_stem in prefetch_call["context"]["do_not_repeat"]
        assert prefetch_call["context"]["difficulty_level"] == "basic"

        rem_call = next(c for c in llm.calls if c["prompt_name"] == "generate_remediation_question")
        assert node_a_stem in rem_call["context"]["do_not_repeat"]
        assert rem_call["context"]["difficulty_level"] == "basic"
    finally:
        await engine.dispose()


async def test_ingest_difficulty_level_persistence_validation_and_patch(test_settings) -> None:
    """POST /ingest persists difficulty_level, validates enum (422), and PATCH /settings updates it."""
    engine = _make_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    class _LevelFakeLLM(LLMProvider):
        def __init__(self, settings):
            super().__init__(settings)
            self.pack_levels: list[str] = []

        async def generate_structured(
            self,
            prompt_name: str,
            context: dict[str, Any],
            response_model,
            thinking_budget: int | None = None,
            temperature: float | None = None,
        ):
            if prompt_name in ("extract_graph", "extract_graph_syllabus"):
                return response_model.model_validate(
                    SyllabusGraphPayload(
                        title="History Basics",
                        nodes=[
                            ConceptNodePayload(
                                concept_key="stone_age",
                                name="Stone Age",
                                description="Early human tools.",
                                source_chunk_indices=[0],
                            )
                        ],
                        edges=[],
                    ).model_dump()
                )
            self.pack_levels.append(context.get("difficulty_level", ""))
            return response_model.model_validate(
                StudyPackPayload(
                    notes_markdown="### Stone Age\nSimple stone tools.",
                    questions=[
                        GeneratedQuestionPayload(
                            question_type="mcq",
                            question_text="What material were early Stone Age tools made from?",
                            options=["Stone", "Iron", "Steel", "Plastic"],
                            correct_answer="Stone",
                            source_page_range=None
                            if prompt_name.endswith("syllabus")
                            else "p. 1",
                            micro_explanation="Early humans shaped stone tools.",
                        )
                    ],
                ).model_dump()
            )

    llm = _LevelFakeLLM(test_settings)
    try:
        async with session_factory() as s:
            _user, headers = await create_test_user_and_headers(s, test_settings)

        app = _build_app(session_factory, test_settings, llm)
        pdf = build_pdf_bytes(
            [
                "Chapter 1: Stone Age\n"
                "Early humans lived in caves and made simple tools from stone to gather food "
                "and hunt animals safely across forests and river valleys in ancient times."
            ]
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            # Invalid difficulty_level -> 422
            bad_resp = await client.post(
                "/api/workspaces/ingest",
                files={"file": ("ch1.pdf", pdf, "application/pdf")},
                data={"difficulty_level": "impossible"},
                headers=headers,
            )
            assert bad_resp.status_code == 422

            # Valid explicit difficulty_level='basic'
            resp = await client.post(
                "/api/workspaces/ingest",
                files={"file": ("ch1.pdf", pdf, "application/pdf")},
                data={"difficulty_level": "basic", "question_types_json": '["mcq"]'},
                headers=headers,
            )
            assert resp.status_code == 202
            body = resp.json()
            assert body["difficulty_level"] == "basic"
            ws_id = body["workspace_id"]

            assert llm.pack_levels == ["basic"]

            graph_resp = await client.get(f"/api/workspaces/{ws_id}/graph", headers=headers)
            assert graph_resp.status_code == 200
            assert graph_resp.json()["difficulty_level"] == "basic"

            status_resp = await client.get(f"/api/workspaces/{ws_id}/ingest-status", headers=headers)
            assert status_resp.status_code == 200
            assert status_resp.json()["difficulty_level"] == "basic"

            list_resp = await client.get("/api/workspaces", headers=headers)
            assert list_resp.status_code == 200
            assert list_resp.json()["workspaces"][0]["difficulty_level"] == "basic"

            patch_resp = await client.patch(
                f"/api/workspaces/{ws_id}/settings",
                json={"difficulty_level": "advanced"},
                headers=headers,
            )
            assert patch_resp.status_code == 200
            assert patch_resp.json()["difficulty_level"] == "advanced"
    finally:
        await engine.dispose()
