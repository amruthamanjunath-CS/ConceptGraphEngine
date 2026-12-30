"""Tests for Study Pack, multi-format questions, SHA-256 dedup, keyword grading, remediation, topic lock & CORS 500."""

from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api.routes.diagnostic import get_session_factory_dependency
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
    GeneratedQuestionPayload,
    SemanticKeywordCheckPayload,
    StudyPackPayload,
)
from app.schemas.graph import (
    ConceptNodePayload,
    PrerequisiteEdgePayload,
    SyllabusGraphPayload,
)
from app.services.diagnostic import (
    deduplicate_required_keywords,
    grade_answer_detailed,
    grade_answer_with_semantic_check,
)
from app.services.graph_builder import compute_content_hash, extract_source_chunks_from_pdf
from tests.conftest import build_pdf_bytes, create_test_user_and_headers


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


class _UpgradeFakeLLM(LLMProvider):
    """Deterministic fake LLM tracking prompt calls, formats, and temperatures."""

    def __init__(self, settings, fail_node_keys: set[str] | None = None):
        super().__init__(settings)
        self.calls: list[dict[str, Any]] = []
        self.fail_node_keys = fail_node_keys or set()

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
        if prompt_name == "extract_graph":
            payload = SyllabusGraphPayload(
                title="Thermodynamics Fundamentals",
                nodes=[
                    ConceptNodePayload(
                        concept_key="zeroth_law",
                        name="Zeroth Law",
                        description="Thermal equilibrium definition.",
                        source_chunk_indices=[0],
                    ),
                    ConceptNodePayload(
                        concept_key="first_law",
                        name="First Law",
                        description="Energy conservation delta U = Q - W.",
                        source_chunk_indices=[1],
                    ),
                ],
                edges=[
                    PrerequisiteEdgePayload(
                        source_key="zeroth_law",
                        target_key="first_law",
                        weight=0.9,
                        rationale="Temperature precedes energy transfer.",
                    )
                ],
            )
            return response_model.model_validate(payload.model_dump())

        if prompt_name == "generate_study_pack":
            if context["concept_key"] in self.fail_node_keys:
                raise RuntimeError("Simulated node build failure")

            requested = [f.strip() for f in context["requested_formats"].split(",") if f.strip()]
            questions: list[GeneratedQuestionPayload] = []
            for fmt in requested:
                if fmt == "mcq":
                    questions.append(
                        GeneratedQuestionPayload(
                            question_type="mcq",
                            question_text=f"MCQ on {context['concept_name']}",
                            options=["Equilibrium", "Entropy", "Pressure", "Volume"],
                            correct_answer="Equilibrium",
                            micro_explanation="Based on page 1.",
                            source_page_range="p. 1",
                        )
                    )
                elif fmt == "short_answer":
                    questions.append(
                        GeneratedQuestionPayload(
                            question_type="short_answer",
                            question_text=f"State the core idea of {context['concept_name']}.",
                            correct_answer="thermal equilibrium transitive",
                            accepted_answers=["thermal equilibrium is transitive"],
                            required_keywords=["thermal", "equilibrium", "transitive"],
                            model_answer="If A is in thermal equilibrium with B and B with C, then A is with C.",
                            micro_explanation="Core definition from p. 1.",
                            source_page_range="p. 1",
                        )
                    )
                elif fmt == "long_answer":
                    questions.append(
                        GeneratedQuestionPayload(
                            question_type="long_answer",
                            question_text=f"Explain {context['concept_name']} in detail.",
                            correct_answer="conservation internal energy heat work",
                            required_keywords=["conservation", "internal energy", "heat", "work"],
                            model_answer="Energy is conserved: change in internal energy equals heat minus work.",
                            micro_explanation="Core derivation from p. 2.",
                            source_page_range="p. 2",
                        )
                    )
                elif fmt == "applied":
                    questions.append(
                        GeneratedQuestionPayload(
                            question_type="applied",
                            question_text=f"Compute delta U for {context['concept_name']} with Q=500J, W=200J.",
                            correct_answer="300 J",
                            accepted_answers=["300J", "300"],
                            required_keywords=["300", "delta U", "Q - W"],
                            model_answer="delta U = Q - W = 500 - 200 = 300 J.",
                            micro_explanation="Direct application of delta U = Q - W.",
                            source_page_range="p. 2",
                        )
                    )

            pack = StudyPackPayload(
                notes_markdown=f"### {context['concept_name']}\n- **Key idea**: grounded notes.",
                questions=questions,
            )
            return response_model.model_validate(pack.model_dump())

        if prompt_name == "generate_remediation_question":
            q = GeneratedQuestionPayload(
                question_type=context["target_question_type"],
                question_text=f"Reframed remediation for {context['concept_name']} missing {context['missing_keywords']}",
                options=(
                    ["Choice A", "Choice B", "Choice C", "Choice D"]
                    if context["target_question_type"] == "mcq"
                    else []
                ),
                correct_answer="Choice B" if context["target_question_type"] == "mcq" else "thermal equilibrium",
                required_keywords=(
                    [] if context["target_question_type"] == "mcq" else ["thermal", "equilibrium"]
                ),
                model_answer="Reframed model answer.",
                source_page_range="p. 1",
                micro_explanation="Targets the exact missed concept.",
            )
            return response_model.model_validate(q.model_dump())

        raise AssertionError(f"Unexpected prompt_name: {prompt_name}")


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


def test_source_chunks_extraction_and_page_ranges() -> None:
    """PyMuPDF chunk extractor tags page ranges and respects max_chunk_chars."""
    pdf_bytes = build_pdf_bytes(
        [
            "Module 1: Zeroth Law\nThermal equilibrium is transitive.",
            "Module 2: First Law\nInternal energy change equals Q minus W.",
        ]
    )
    chunks = extract_source_chunks_from_pdf(pdf_bytes, max_bytes=1_000_000, max_chunk_chars=600)
    assert len(chunks) == 1
    assert chunks[0].page_range == "pp. 1-2"
    assert chunks[0].module_hint is not None

    # Tight max_chunk_chars forces split into separate page-range chunks
    split_chunks = extract_source_chunks_from_pdf(pdf_bytes, max_bytes=1_000_000, max_chunk_chars=65)
    assert len(split_chunks) >= 2
    assert split_chunks[0].page_range == "p. 1"


def test_keyword_first_flexible_grading_no_grammar_penalty(test_settings) -> None:
    """Grading ignores grammar/punctuation/plurals/minor typos and reports matched/missing keywords."""
    q_short = DiagnosticQuestion(
        workspace_id=uuid4(),
        node_id=uuid4(),
        user_id="u1",
        question_type="short_answer",
        question_text="Define zeroth law",
        options=[],
        correct_answer="thermal equilibrium transitive",
        accepted_answers=[],
        required_keywords=["thermal", "equilibrium", "transitive"],
        model_answer="Thermal equilibrium is transitive.",
        micro_explanation="Expl.",
    )
    # Poor grammar, punctuation, plural & minor typo ("equilibrum") -> still passes 2/3 >= 0.6!
    res_pass = grade_answer_detailed(
        q_short,
        "uhh basically thermals equilibrum!! yeah",
        settings=test_settings,
    )
    assert res_pass.is_correct is True
    assert "thermal" in res_pass.matched_keywords
    assert "equilibrium" in res_pass.matched_keywords
    assert res_pass.missing_keywords == ["transitive"]

    # Only 1/3 keywords -> fails (0.33 < 0.6)
    res_fail = grade_answer_detailed(q_short, "something about thermal only", settings=test_settings)
    assert res_fail.is_correct is False
    assert res_fail.matched_keywords == ["thermal"]
    assert set(res_fail.missing_keywords) == {"equilibrium", "transitive"}

    # Long answer threshold (0.55): 3/4 = 0.75 passes
    q_long = DiagnosticQuestion(
        workspace_id=uuid4(),
        node_id=uuid4(),
        user_id="u1",
        question_type="long_answer",
        question_text="Explain first law",
        options=[],
        correct_answer="conservation",
        accepted_answers=[],
        required_keywords=["conservation", "internal energy", "heat", "work"],
        micro_explanation="Expl.",
    )
    long_res = grade_answer_detailed(
        q_long,
        "energy conservation means heats minus works changes something",
        settings=test_settings,
    )
    assert long_res.is_correct is True
    assert set(long_res.matched_keywords) == {"conservation", "heat", "work"}
    assert long_res.missing_keywords == ["internal energy"]


async def test_sha256_dedup_same_user_and_public_canonical_clone(test_settings) -> None:
    """Re-uploading the same PDF returns reused_existing=true with 0 LLM calls (same user or public canonical)."""
    engine = _make_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    fake_llm = _UpgradeFakeLLM(test_settings)

    try:
        async with session_factory() as seed_session:
            _, user_a_headers = await create_test_user_and_headers(
                seed_session, test_settings, email="a@example.com"
            )
            _, user_b_headers = await create_test_user_and_headers(
                seed_session, test_settings, email="b@example.com"
            )

        app = _build_app(session_factory, test_settings, fake_llm)
        pdf_bytes = build_pdf_bytes(
            ["Module 1: Zeroth Law", "Module 2: First Law energy Q - W"]
        )
        expected_hash = compute_content_hash(pdf_bytes)

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            # First upload by User A -> 202 Accepted
            r1 = await client.post(
                "/api/workspaces/ingest",
                files={"file": ("thermo.pdf", pdf_bytes, "application/pdf")},
                data={"question_types_json": '["short_answer"]'},
                headers=user_a_headers,
            )
            assert r1.status_code == 202
            ws_a_id = r1.json()["workspace_id"]
            assert r1.json()["content_hash"] == expected_hash
            calls_after_first = len(fake_llm.calls)
            assert calls_after_first == 3  # 1 extract_graph + 2 study packs

            # Re-upload by User A -> 200 OK reused_existing=True, 0 LLM calls
            r2 = await client.post(
                "/api/workspaces/ingest",
                files={"file": ("thermo_copy.pdf", pdf_bytes, "application/pdf")},
                headers=user_a_headers,
            )
            assert r2.status_code == 200
            assert r2.json()["workspace_id"] == ws_a_id
            assert r2.json()["reused_existing"] is True
            assert len(fake_llm.calls) == calls_after_first

            # Mark User A's workspace public canonical
            patch_resp = await client.patch(
                f"/api/workspaces/{ws_a_id}/settings",
                json={"is_public": True},
                headers=user_a_headers,
            )
            assert patch_resp.status_code == 200

            # User B uploads same PDF -> clones canonical workspace with 0 LLM calls!
            r3 = await client.post(
                "/api/workspaces/ingest",
                files={"file": ("thermo_b.pdf", pdf_bytes, "application/pdf")},
                headers=user_b_headers,
            )
            assert r3.status_code == 200
            assert r3.json()["reused_existing"] is True
            assert r3.json()["workspace_id"] != ws_a_id
            assert r3.json()["node_count"] == 2
            assert len(fake_llm.calls) == calls_after_first

            # Verify User B owns their cloned workspace and its source_chunks & questions
            ws_b_id = r3.json()["workspace_id"]
            graph_b = await client.get(
                f"/api/workspaces/{ws_b_id}/graph",
                headers=user_b_headers,
            )
            assert graph_b.status_code == 200
            assert all(n["notes_markdown"] for n in graph_b.json()["nodes"])
    finally:
        await engine.dispose()


async def test_multiformat_on_demand_remediation_topic_lock_and_exhaustion(test_settings) -> None:
    """Verify selective format pre-gen, on-demand generation, remediation queue, topic lock & exhaustion."""
    engine = _make_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    fake_llm = _UpgradeFakeLLM(test_settings)

    try:
        async with session_factory() as seed_session:
            user, headers = await create_test_user_and_headers(
                seed_session, test_settings, email="eng@example.com"
            )

        app = _build_app(session_factory, test_settings, fake_llm)
        pdf_bytes = build_pdf_bytes(
            [
                "Module 1: Zeroth Law\nThermal equilibrium is transitive.",
                "Module 2: First Law\ndelta U = Q - W",
            ]
        )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
            headers=headers,
        ) as client:
            # Pre-generate ONLY short_answer (no mcq!)
            ingest_resp = await client.post(
                "/api/workspaces/ingest",
                files={"file": ("eng.pdf", pdf_bytes, "application/pdf")},
                data={"question_types_json": '["short_answer"]'},
            )
            assert ingest_resp.status_code == 202
            ws_id = ingest_resp.json()["workspace_id"]

            graph = (await client.get(f"/api/workspaces/{ws_id}/graph")).json()
            nodes_by_key = {n["concept_key"]: n for n in graph["nodes"]}
            first_law_id = nodes_by_key["first_law"]["id"]

            # Switching to 'applied' (not yet generated) while topic-locked returns format_not_generated
            not_gen = await client.post(
                f"/api/workspaces/{ws_id}/diagnostic/next",
                json={"locked_node_id": first_law_id, "question_type": "applied"},
            )
            assert not_gen.status_code == 200
            assert not_gen.json()["status"] == "format_not_generated"
            assert not_gen.json()["question"] is None

            # 1-click on-demand generation from saved source_chunks (no re-upload!)
            gen_fmt = await client.post(
                f"/api/workspaces/{ws_id}/nodes/{first_law_id}/generate-format",
                json={"question_type": "applied"},
            )
            assert gen_fmt.status_code == 200
            assert gen_fmt.json()["generated_count"] == 1

            # Request locked short_answer question on first_law
            q_resp = await client.post(
                f"/api/workspaces/{ws_id}/diagnostic/next",
                json={"locked_node_id": first_law_id, "question_type": "short_answer"},
            )
            assert q_resp.status_code == 200
            q_data = q_resp.json()
            assert q_data["status"] == "ok"
            assert q_data["locked_node_id"] == first_law_id
            assert q_data["question"]["model_answer"] is not None
            assert q_data["question"]["required_keywords"] == ["thermal", "equilibrium", "transitive"]
            q_id = q_data["question"]["question_id"]

            # Submit WRONG answer -> triggers background remediation question (origin="remediation")
            # AND returns root_gap (zeroth_law != first_law) so UI shows polite choice!
            wrong_sub = await client.post(
                f"/api/workspaces/{ws_id}/diagnostic/submit",
                json={"question_id": q_id, "user_answer": "totally unrelated guess"},
            )
            assert wrong_sub.status_code == 200
            w = wrong_sub.json()
            assert w["is_correct"] is False
            assert w["root_gap"]["concept_key"] == "zeroth_law"
            assert len(w["missing_keywords"]) == 3

            # Verify remediation question was appended in background with origin="remediation"
            async with session_factory() as check_session:
                rem_rows = (
                    await check_session.execute(
                        select(DiagnosticQuestion).where(
                            DiagnosticQuestion.workspace_id == UUID(ws_id),
                            DiagnosticQuestion.origin == "remediation",
                        )
                    )
                ).scalars().all()
                assert len(rem_rows) == 1
                rem_q_id = str(rem_rows[0].id)

            # Next locked request serves the unseen remediation question (zero repeats, no switch!)
            next_locked = await client.post(
                f"/api/workspaces/{ws_id}/diagnostic/next",
                json={"locked_node_id": first_law_id, "question_type": "short_answer"},
            )
            assert next_locked.status_code == 200
            assert next_locked.json()["status"] == "ok"
            assert next_locked.json()["question"]["question_id"] == rem_q_id
            assert next_locked.json()["question"]["origin"] == "remediation"

            # Answer it CORRECTLY (even with casual grammar) -> no new remediation spawned
            rem_sub = await client.post(
                f"/api/workspaces/{ws_id}/diagnostic/submit",
                json={"question_id": rem_q_id, "user_answer": "thermal equilibrium!"},
            )
            assert rem_sub.status_code == 200
            assert rem_sub.json()["is_correct"] is True

            # Now all unseen short_answer Qs for first_law are answered -> topic_exhausted!
            exhausted = await client.post(
                f"/api/workspaces/{ws_id}/diagnostic/next",
                json={"locked_node_id": first_law_id, "question_type": "short_answer"},
            )
            assert exhausted.status_code == 200
            assert exhausted.json()["status"] == "topic_exhausted"
            assert exhausted.json()["question"] is None

            # allow_repeat=True clones fresh unseen repeat rows (no 409 Conflict!)
            repeated = await client.post(
                f"/api/workspaces/{ws_id}/diagnostic/next",
                json={
                    "locked_node_id": first_law_id,
                    "question_type": "short_answer",
                    "allow_repeat": True,
                },
            )
            assert repeated.status_code == 200
            assert repeated.json()["status"] == "ok"
            assert repeated.json()["question"]["origin"] == "repeat"
            assert repeated.json()["question"]["node_id"] == first_law_id

            # Prioritize endpoint works on a ready node cleanly
            prio = await client.post(
                f"/api/workspaces/{ws_id}/nodes/{first_law_id}/prioritize"
            )
            assert prio.status_code == 200
            assert prio.json()["pack_status"] == "ready"
            assert prio.json()["prioritized"] is False
    finally:
        await engine.dispose()


async def test_partial_study_pack_failure_and_global_cors_500(test_settings) -> None:
    """Partial study pack failure marks only failing node; unhandled 500 returns JSON + CORS headers."""
    test_settings = test_settings.model_copy(
        update={"study_pack_max_retries": 2, "study_pack_retry_backoff_seconds": 0.01}
    )
    engine = _make_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    fake_llm = _UpgradeFakeLLM(test_settings, fail_node_keys={"first_law"})

    try:
        async with session_factory() as seed_session:
            _, headers = await create_test_user_and_headers(
                seed_session, test_settings, email="cors@example.com"
            )

        app = _build_app(session_factory, test_settings, fake_llm)

        @app.get("/_boom_test")
        async def _boom():
            raise RuntimeError("boom!")

        pdf_bytes = build_pdf_bytes(["Module 1: Zeroth", "Module 2: First"])
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
            base_url="http://testserver",
            headers=headers,
        ) as client:
            ingest = await client.post(
                "/api/workspaces/ingest",
                files={"file": ("partial.pdf", pdf_bytes, "application/pdf")},
            )
            assert ingest.status_code == 202
            ws_id = ingest.json()["workspace_id"]

            st = (await client.get(f"/api/workspaces/{ws_id}/ingest-status")).json()
            assert st["ingest_status"] == "completed"
            assert st["ready_node_count"] == 1
            assert st["failed_node_count"] == 1

            # Verify global 500 handler includes JSON detail + CORS headers
            boom_resp = await client.get(
                "/_boom_test",
                headers={"Origin": test_settings.cors_origins[0]},
            )
            assert boom_resp.status_code == 500
            assert "Internal server error" in boom_resp.json()["detail"]
            assert boom_resp.headers.get("access-control-allow-origin") == test_settings.cors_origins[0]
    finally:
        await engine.dispose()


def test_deduplicate_keywords_and_cs_synonyms(test_settings) -> None:
    """Clean generic verbs/acronym duplicates and match common CS synonyms + hyphens."""
    raw = [
        "FIFO",
        "First-In, First-Out",
        "added",
        "removed",
        "enqueue",
        "array overflow",
        "fixed size",
    ]
    cleaned = deduplicate_required_keywords(raw)
    assert cleaned == ["FIFO", "enqueue", "array overflow", "fixed size"]

    q = DiagnosticQuestion(
        workspace_id=uuid4(),
        node_id=uuid4(),
        user_id="u1",
        question_type="long_answer",
        question_text="Explain queue operations and limits.",
        options=[],
        correct_answer="FIFO enqueue dequeue fixed size",
        accepted_answers=[],
        required_keywords=["FIFO", "enqueue", "dequeue", "fixed size"],
        micro_explanation="Expl.",
    )
    # Uses expansion + hyphens + synonyms (first-in-first-out, insert, remove, static)
    res = grade_answer_detailed(
        q,
        "A queue is first-in-first-out where we insert at rear, remove from front, and it has a static size.",
        settings=test_settings,
    )
    assert res.is_correct is True
    assert res.grading_status == "correct"
    assert res.score_percent == 100
    assert res.missing_keywords == []
    assert res.feedback_note is not None and "100%" in res.feedback_note


async def test_borderline_semantic_check_and_partial_credit(test_settings) -> None:
    """Borderline answers trigger minimal-thinking semantic check on missing keywords & partial credit."""
    q = DiagnosticQuestion(
        workspace_id=uuid4(),
        node_id=uuid4(),
        user_id="u1",
        question_type="long_answer",
        question_text="Compare static array vs linked queue.",
        options=[],
        correct_answer="array overflow, dynamic allocation, empty condition",
        accepted_answers=[],
        required_keywords=["array overflow", "dynamic allocation", "empty condition"],
        model_answer="Static arrays hit overflow; linked lists allocate dynamically; empty when FRONT=REAR=NULL.",
        micro_explanation="Expl.",
    )

    class _SemanticFakeLLM(LLMProvider):
        def __init__(self, settings, matched_extra: list[str], fail: bool = False):
            super().__init__(settings)
            self.matched_extra = matched_extra
            self.fail = fail
            self.called_prompts: list[tuple[str, int | None]] = []

        async def generate_structured(
            self,
            prompt_name: str,
            context: dict[str, Any],
            response_model,
            thinking_budget: int | None = None,
            temperature: float | None = None,
        ):
            self.called_prompts.append((prompt_name, thinking_budget))
            if self.fail:
                raise RuntimeError("transient LLM outage")
            return response_model.model_validate(
                SemanticKeywordCheckPayload(
                    matched_missing_keywords=self.matched_extra,
                    note="Expressed dynamic memory sizing clearly",
                ).model_dump()
            )

    # 1/3 deterministic = 0.33 < 0.35 -> semantic check NOT called
    low_llm = _SemanticFakeLLM(test_settings, ["dynamic allocation"])
    low_res = await grade_answer_with_semantic_check(
        q, "array overflow happens", settings=test_settings, llm_provider=low_llm
    )
    assert low_res.grading_status == "incorrect"
    assert low_res.score_percent == 33
    assert low_llm.called_prompts == []

    # Partial credit without semantic upgrade: 2/4 = 50% (between 0.40 and 0.55)
    q_four = DiagnosticQuestion(
        workspace_id=uuid4(),
        node_id=uuid4(),
        user_id="u1",
        question_type="long_answer",
        question_text="Describe queue properties.",
        options=[],
        correct_answer="four concepts",
        accepted_answers=[],
        required_keywords=["array overflow", "dynamic allocation", "empty condition", "wrap around"],
        micro_explanation="Expl.",
    )
    no_upgrade_llm = _SemanticFakeLLM(test_settings, [])
    partial_res = await grade_answer_with_semantic_check(
        q_four,
        "We handle array overflow and dynamic allocation.",
        settings=test_settings,
        llm_provider=no_upgrade_llm,
    )
    assert partial_res.is_correct is False
    assert partial_res.grading_status == "partial"
    assert partial_res.score_percent == 50
    assert partial_res.feedback_note is not None
    assert "50%" in partial_res.feedback_note
    assert "Nailed" in partial_res.feedback_note and "missed" in partial_res.feedback_note
    assert no_upgrade_llm.called_prompts == [
        ("check_semantic_keywords", test_settings.gemini_diagnostic_thinking_budget)
    ]

    # Borderline promoted by semantic check -> correct (75%)
    promote_llm = _SemanticFakeLLM(test_settings, ["empty condition"])
    promoted = await grade_answer_with_semantic_check(
        q_four,
        "Handles array overflow and dynamic allocation when front and rear point to nothing.",
        settings=test_settings,
        llm_provider=promote_llm,
    )
    assert promoted.is_correct is True
    assert promoted.grading_status == "correct"
    assert promoted.score_percent == 75
    assert "empty condition" in promoted.matched_keywords

    # Semantic LLM error falls back gracefully to deterministic partial score
    failing_llm = _SemanticFakeLLM(test_settings, [], fail=True)
    fallback = await grade_answer_with_semantic_check(
        q_four,
        "Handles array overflow and dynamic allocation.",
        settings=test_settings,
        llm_provider=failing_llm,
    )
    assert fallback.grading_status == "partial"
    assert fallback.score_percent == 50


async def test_generate_format_rejects_silent_zero_questions(test_settings) -> None:
    """On-demand generation raises 422 explaining missing source_chunks or 0 usable LLM questions."""
    engine = _make_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    class _EmptyPackLLM(LLMProvider):
        async def generate_structured(
            self,
            prompt_name: str,
            context: dict[str, Any],
            response_model,
            thinking_budget: int | None = None,
            temperature: float | None = None,
        ):
            return response_model.model_validate(
                StudyPackPayload(notes_markdown="### Notes", questions=[]).model_dump()
            )

    try:
        async with session_factory() as seed:
            user, headers = await create_test_user_and_headers(
                seed, test_settings, email="emptygen@example.com"
            )
            # Legacy workspace with 0 source_chunks
            legacy_ws = Workspace(
                owner_id=user.id,
                title="Legacy WS",
                source_filename="old.pdf",
                ingest_status="completed",
                ingest_progress=100,
                enabled_question_types=["mcq"],
                settings={"p_init": 0.25, "p_transit": 0.15, "p_slip": 0.1, "p_guess": 0.2, "mastery_threshold": 0.85},
            )
            seed.add(legacy_ws)
            await seed.flush()
            legacy_node = ConceptNode(
                workspace_id=legacy_ws.id,
                concept_key="legacy_topic",
                name="Legacy Topic",
                description="Old node",
                pack_status="ready",
            )
            seed.add(legacy_node)

            # Modern workspace with a source_chunk, but LLM returns 0 questions
            modern_ws = Workspace(
                owner_id=user.id,
                title="Modern WS",
                source_filename="new.pdf",
                ingest_status="completed",
                ingest_progress=100,
                enabled_question_types=["mcq"],
                settings={"p_init": 0.25, "p_transit": 0.15, "p_slip": 0.1, "p_guess": 0.2, "mastery_threshold": 0.85},
            )
            seed.add(modern_ws)
            await seed.flush()
            seed.add(
                SourceChunk(
                    workspace_id=modern_ws.id,
                    chunk_index=0,
                    page_range="p. 1",
                    content_text="Brief intro text.",
                )
            )
            modern_node = ConceptNode(
                workspace_id=modern_ws.id,
                concept_key="modern_topic",
                name="Modern Topic",
                description="New node",
                pack_status="ready",
            )
            seed.add(modern_node)
            await seed.commit()
            legacy_ws_id, legacy_node_id = legacy_ws.id, legacy_node.id
            modern_ws_id, modern_node_id = modern_ws.id, modern_node.id

        app = _build_app(session_factory, test_settings, _EmptyPackLLM(test_settings))
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
            headers=headers,
        ) as client:
            r_legacy = await client.post(
                f"/api/workspaces/{legacy_ws_id}/nodes/{legacy_node_id}/generate-format",
                json={"question_type": "applied"},
            )
            assert r_legacy.status_code == 422
            assert "source chunks" in r_legacy.json()["detail"].lower()

            r_empty = await client.post(
                f"/api/workspaces/{modern_ws_id}/nodes/{modern_node_id}/generate-format",
                json={"question_type": "long_answer"},
            )
            assert r_empty.status_code == 422
            assert "0 usable questions" in r_empty.json()["detail"].lower()
    finally:
        await engine.dispose()


async def test_study_pack_auto_retry_and_owner_only_retry_endpoint(test_settings) -> None:
    """Study pack auto-retries transient errors, records pack_error on failure, and supports owner-only retry-pack."""
    from app.core.llm import LLMRateLimitError

    fast_settings = test_settings.model_copy(
        update={"study_pack_max_retries": 2, "study_pack_retry_backoff_seconds": 0.01}
    )
    engine = _make_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    class _FlakyPackLLM(LLMProvider):
        def __init__(self, settings):
            super().__init__(settings)
            self.attempts_by_node: dict[str, int] = {}
            self.force_fail_first_law = True

        async def generate_structured(
            self,
            prompt_name: str,
            context: dict[str, Any],
            response_model,
            thinking_budget: int | None = None,
            temperature: float | None = None,
        ):
            if prompt_name == "extract_graph":
                payload = SyllabusGraphPayload(
                    title="Retry Test Course",
                    nodes=[
                        ConceptNodePayload(
                            concept_key="zeroth_law",
                            name="Zeroth Law",
                            description="Thermal equilibrium.",
                            source_chunk_indices=[0],
                        ),
                        ConceptNodePayload(
                            concept_key="first_law",
                            name="First Law",
                            description="Energy conservation.",
                            source_chunk_indices=[1],
                        ),
                    ],
                    edges=[
                        PrerequisiteEdgePayload(
                            source_key="zeroth_law",
                            target_key="first_law",
                            weight=0.9,
                            rationale="Prerequisite.",
                        )
                    ],
                )
                return response_model.model_validate(payload.model_dump())

            if prompt_name == "generate_study_pack":
                key = context["concept_key"]
                self.attempts_by_node[key] = self.attempts_by_node.get(key, 0) + 1
                # zeroth_law fails twice (429), succeeds on 3rd attempt (within max_retries=2)
                if key == "zeroth_law" and self.attempts_by_node[key] < 3:
                    raise LLMRateLimitError("429 quota exceeded")
                # first_law always fails during initial ingest until force_fail_first_law is cleared
                if key == "first_law" and self.force_fail_first_law:
                    raise LLMRateLimitError("429 persistent rate limit")
                pack = StudyPackPayload(
                    notes_markdown=f"### {context['concept_name']}\nRecovered notes.",
                    questions=[
                        GeneratedQuestionPayload(
                            question_type="mcq",
                            question_text=f"MCQ for {context['concept_name']}",
                            options=["A", "B", "C", "D"],
                            correct_answer="A",
                            micro_explanation="Grounded.",
                            source_page_range="p. 1",
                        )
                    ],
                )
                return response_model.model_validate(pack.model_dump())

            raise AssertionError(f"Unexpected prompt_name: {prompt_name}")

    fake_llm = _FlakyPackLLM(fast_settings)
    try:
        async with session_factory() as seed:
            _owner, owner_headers = await create_test_user_and_headers(
                seed, fast_settings, email="retry-owner@example.com"
            )
            _other, other_headers = await create_test_user_and_headers(
                seed, fast_settings, email="retry-other@example.com"
            )

        app = _build_app(session_factory, fast_settings, fake_llm)
        pdf_bytes = build_pdf_bytes(["Module 1: Zeroth Law", "Module 2: First Law"])

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            ingest = await client.post(
                "/api/workspaces/ingest",
                files={"file": ("retry.pdf", pdf_bytes, "application/pdf")},
                data={"question_types_json": '["mcq"]'},
                headers=owner_headers,
            )
            assert ingest.status_code == 202
            ws_id = ingest.json()["workspace_id"]

            # zeroth_law succeeded on attempt 3 (auto-retry worked!); first_law failed after 3 attempts
            assert fake_llm.attempts_by_node["zeroth_law"] == 3
            assert fake_llm.attempts_by_node["first_law"] == 3

            graph = (
                await client.get(f"/api/workspaces/{ws_id}/graph", headers=owner_headers)
            ).json()
            by_key = {n["concept_key"]: n for n in graph["nodes"]}
            assert by_key["zeroth_law"]["pack_status"] == "ready"
            assert by_key["zeroth_law"]["pack_error"] is None
            assert by_key["first_law"]["pack_status"] == "failed"
            assert by_key["first_law"]["pack_error"] is not None
            assert "429" in by_key["first_law"]["pack_error"]

            first_law_id = by_key["first_law"]["id"]

            # Unauthenticated -> 401
            unauth = await client.post(f"/api/workspaces/{ws_id}/nodes/{first_law_id}/retry-pack")
            assert unauth.status_code == 401

            # Non-owner -> 404
            other_retry = await client.post(
                f"/api/workspaces/{ws_id}/nodes/{first_law_id}/retry-pack",
                headers=other_headers,
            )
            assert other_retry.status_code == 404

            # Owner retries now that transient issue cleared -> node becomes ready and pack_error clears
            fake_llm.force_fail_first_law = False
            owner_retry = await client.post(
                f"/api/workspaces/{ws_id}/nodes/{first_law_id}/retry-pack",
                headers=owner_headers,
            )
            assert owner_retry.status_code == 200
            assert owner_retry.json()["scheduled"] is True

            status_after = (
                await client.get(f"/api/workspaces/{ws_id}/ingest-status", headers=owner_headers)
            ).json()
            first_after = next(n for n in status_after["nodes"] if n["node_id"] == first_law_id)
            assert first_after["pack_status"] == "ready"
            assert first_after["pack_error"] is None
    finally:
        await engine.dispose()
