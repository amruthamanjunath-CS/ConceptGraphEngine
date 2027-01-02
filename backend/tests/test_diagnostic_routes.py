"""Route-level tests for POST /api/workspaces/{id}/diagnostic/next and /submit."""

from typing import Any
from uuid import uuid4

import httpx
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api.routes.diagnostic import get_session_factory_dependency
from app.api.routes.workspaces import get_llm_dependency
from app.core.config import get_settings
from app.core.database import get_db_session
from app.core.llm import LLMRateLimitError, LLMProvider, LLMTimeoutError
from app.main import create_app
from app.models import Base
from app.models.diagnostic_question import DiagnosticQuestion
from app.schemas.diagnostic import GeneratedQuestionPayload
from app.schemas.graph import (
    ConceptNodePayload,
    PrerequisiteEdgePayload,
    SyllabusGraphPayload,
)
from app.services.graph_builder import ingest_syllabus
from tests.conftest import build_pdf_bytes, create_test_user_and_headers


class _DiagnosticFakeLLMProvider(LLMProvider):
    """Fake LLM returning deterministic graph or question payloads without network calls."""

    def __init__(self, settings, graph_payload: SyllabusGraphPayload | None = None, exc: Exception | None = None):
        super().__init__(settings)
        self._graph_payload = graph_payload
        self._exc = exc
        self.question_calls: list[dict[str, Any]] = []

    async def generate_structured(
        self,
        prompt_name: str,
        context: dict[str, Any],
        response_model,
        thinking_budget: int | None = None,
        temperature: float | None = None,
    ):
        if self._exc is not None:
            raise self._exc
        if prompt_name == "extract_graph":
            assert self._graph_payload is not None
            return response_model.model_validate(self._graph_payload.model_dump())
        if prompt_name == "generate_question":
            call_num = len(self.question_calls) + 1
            self.question_calls.append({**context, "thinking_budget": thinking_budget})
            distinct_templates = [
                f"Define the core purpose of {context['concept_name']}.",
                f"Why is {context['concept_name']} applied in practice?",
                f"Which scenario illustrates {context['concept_name']} failing?",
                f"Compare key trade-offs inside {context['concept_name']}.",
            ]
            q_text = distinct_templates[(call_num - 1) % len(distinct_templates)]
            if call_num > len(distinct_templates):
                q_text = f"Scenario {call_num}: evaluate {context['concept_name']}."
            payload = GeneratedQuestionPayload(
                question_type=context["target_question_type"],
                question_text=q_text,
                options=(
                    ["Alpha", "Beta", "Gamma", "Delta"]
                    if context["target_question_type"] == "mcq"
                    else []
                ),
                correct_answer="Beta" if context["target_question_type"] == "mcq" else "Beta",
                accepted_answers=["Beta"],
                micro_explanation=f"Bridge explanation for {context['concept_key']}.",
            )
            return response_model.model_validate(payload.model_dump())
        if prompt_name == "generate_remediation_question":
            payload = GeneratedQuestionPayload(
                question_type=context["target_question_type"],
                question_text=f"Remediation check for {context['concept_name']}",
                options=(
                    ["Alpha", "Beta", "Gamma", "Delta"]
                    if context["target_question_type"] == "mcq"
                    else []
                ),
                correct_answer="Beta",
                accepted_answers=["Beta"],
                micro_explanation="Reinforcement explanation.",
            )
            return response_model.model_validate(payload.model_dump())
        raise AssertionError(f"Unexpected prompt_name: {prompt_name}")


def _build_app(db_session, test_settings, llm_provider: LLMProvider):
    app = create_app(settings_override=test_settings)

    async def _override_db():
        yield db_session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_settings] = lambda: test_settings
    app.dependency_overrides[get_llm_dependency] = lambda: llm_provider
    return app


async def _seed_chain_workspace(
    db_session,
    test_settings,
    llm_provider: _DiagnosticFakeLLMProvider,
    owner_id=None,
):
    pdf_bytes = build_pdf_bytes(["Topic A leads to Topic B leads to Topic C."])
    ingest_res = await ingest_syllabus(
        session=db_session,
        llm_provider=llm_provider,
        settings=test_settings,
        pdf_bytes=pdf_bytes,
        filename="chain.pdf",
        owner_id=owner_id,
    )
    return ingest_res.workspace_id


async def test_diagnostic_next_submit_and_root_gap_flow(db_session, test_settings) -> None:
    """Failing a downstream concept should update BKT and isolate the deepest unmastered gap."""
    graph_payload = SyllabusGraphPayload(
        title="Chain Course",
        nodes=[
            ConceptNodePayload(concept_key="node_a", name="Node A"),
            ConceptNodePayload(concept_key="node_b", name="Node B"),
            ConceptNodePayload(concept_key="node_c", name="Node C"),
        ],
        edges=[
            PrerequisiteEdgePayload(source_key="node_a", target_key="node_b", weight=0.9),
            PrerequisiteEdgePayload(source_key="node_b", target_key="node_c", weight=0.8),
        ],
    )
    user, headers = await create_test_user_and_headers(
        db_session, test_settings, email="learner1@example.com"
    )
    fake_llm = _DiagnosticFakeLLMProvider(test_settings, graph_payload=graph_payload)
    workspace_id = await _seed_chain_workspace(
        db_session, test_settings, fake_llm, owner_id=user.id
    )
    app = _build_app(db_session, test_settings, fake_llm)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
        headers=headers,
    ) as client:
        graph_resp = await client.get(f"/api/workspaces/{workspace_id}/graph")
        nodes_by_key = {n["concept_key"]: n["id"] for n in graph_resp.json()["nodes"]}

        # Target downstream node_c directly and submit an incorrect answer
        next_resp = await client.post(
            f"/api/workspaces/{workspace_id}/diagnostic/next",
            json={"target_node_id": nodes_by_key["node_c"]},
        )
        assert next_resp.status_code == 200
        next_data = next_resp.json()
        assert next_data["all_mastered"] is False
        assert next_data["question"]["concept_key"] == "node_c"
        assert "correct_answer" not in next_data["question"]

        q_id = next_data["question"]["question_id"]
        submit_wrong = await client.post(
            f"/api/workspaces/{workspace_id}/diagnostic/submit",
            json={"question_id": q_id, "user_answer": "Alpha"},
        )
        assert submit_wrong.status_code == 200
        wrong_data = submit_wrong.json()
        assert wrong_data["is_correct"] is False
        assert wrong_data["attempts"] == 1
        assert wrong_data["correct_attempts"] == 0
        assert wrong_data["updated_p_mastery"] < wrong_data["previous_p_mastery"]
        assert wrong_data["root_gap"]["concept_key"] == "node_a"
        assert [s["concept_key"] for s in wrong_data["root_gap_trace"]] == [
            "node_c",
            "node_b",
            "node_a",
        ]
        assert wrong_data["recommended_next_node_id"] == nodes_by_key["node_a"]

        # Request next question using failed_node_id -> should drill down to node_a
        drill_resp = await client.post(
            f"/api/workspaces/{workspace_id}/diagnostic/next",
            json={"failed_node_id": nodes_by_key["node_c"]},
        )
        assert drill_resp.status_code == 200
        drill_data = drill_resp.json()
        assert drill_data["selection_reason"] == "root_gap_drilldown"
        assert drill_data["question"]["concept_key"] == "node_a"

        # Submitting same question twice returns 409 Conflict
        dup_resp = await client.post(
            f"/api/workspaces/{workspace_id}/diagnostic/submit",
            json={"question_id": q_id, "user_answer": "Beta"},
        )
        assert dup_resp.status_code == 409

        # Correct answer on node_a increases mastery
        drill_qid = drill_data["question"]["question_id"]
        submit_right = await client.post(
            f"/api/workspaces/{workspace_id}/diagnostic/submit",
            json={"question_id": drill_qid, "user_answer": "b"},
        )
        assert submit_right.status_code == 200
        right_data = submit_right.json()
        assert right_data["is_correct"] is True
        assert right_data["updated_p_mastery"] > right_data["previous_p_mastery"]
        assert right_data["root_gap"] is None
        assert right_data["root_gap_trace"] == []

        # Mastery endpoint reflects both node_c (wrong) and node_a (right)
        mastery_resp = await client.get(f"/api/workspaces/{workspace_id}/mastery")
        assert mastery_resp.status_code == 200
        mastery_by_key = {n["concept_key"]: n for n in mastery_resp.json()["nodes"]}
        assert mastery_by_key["node_a"]["attempts"] == 1
        assert mastery_by_key["node_a"]["correct_attempts"] == 1
        assert mastery_by_key["node_a"]["p_mastery"] == right_data["updated_p_mastery"]
        assert mastery_by_key["node_c"]["attempts"] == 1
        assert mastery_by_key["node_c"]["correct_attempts"] == 0
        assert mastery_by_key["node_c"]["p_mastery"] == wrong_data["updated_p_mastery"]


async def test_diagnostic_all_mastered_and_error_statuses(db_session, test_settings) -> None:
    """Verify all_mastered=True once threshold reached and clean 404/429 error mappings."""
    graph_payload = SyllabusGraphPayload(
        title="Single Node",
        nodes=[ConceptNodePayload(concept_key="only_node", name="Only Node")],
        edges=[],
    )
    user, headers = await create_test_user_and_headers(
        db_session, test_settings, email="learner2@example.com"
    )
    fake_llm = _DiagnosticFakeLLMProvider(test_settings, graph_payload=graph_payload)
    workspace_id = await _seed_chain_workspace(
        db_session, test_settings, fake_llm, owner_id=user.id
    )
    app = _build_app(db_session, test_settings, fake_llm)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
        headers=headers,
    ) as client:
        # Answer correctly until mastery_threshold (0.85) is crossed (takes 2 steps from 0.25)
        answered = 0
        while True:
            nxt = await client.post(
                f"/api/workspaces/{workspace_id}/diagnostic/next",
                json={"question_type": "short_answer"},
            )
            assert nxt.status_code == 200
            nxt_data = nxt.json()
            if nxt_data["all_mastered"]:
                done_resp = nxt_data
                break
            qid = nxt_data["question"]["question_id"]
            sub = await client.post(
                f"/api/workspaces/{workspace_id}/diagnostic/submit",
                json={"question_id": qid, "user_answer": "beta"},
            )
            assert sub.status_code == 200
            answered += 1
            assert answered <= 5

        assert answered == 2
        assert done_resp["all_mastered"] is True
        assert done_resp["question"] is None

        # Missing workspace -> 404
        missing_ws = await client.post(
            f"/api/workspaces/{uuid4()}/diagnostic/next",
            json={},
        )
        assert missing_ws.status_code == 404

        # Missing question -> 404
        missing_q = await client.post(
            f"/api/workspaces/{workspace_id}/diagnostic/submit",
            json={"question_id": str(uuid4()), "user_answer": "x"},
        )
        assert missing_q.status_code == 404

    # 429 rate limit mapping (fresh workspace/owner so node is not yet mastered)
    rate_user, rate_headers = await create_test_user_and_headers(
        db_session, test_settings, email="learner3@example.com"
    )
    rate_workspace_id = await _seed_chain_workspace(
        db_session, test_settings, fake_llm, owner_id=rate_user.id
    )
    rate_limited_llm = _DiagnosticFakeLLMProvider(test_settings, exc=LLMRateLimitError("429"))
    limited_app = _build_app(db_session, test_settings, rate_limited_llm)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=limited_app),
        base_url="http://testserver",
        headers=rate_headers,
    ) as client:
        rate_resp = await client.post(
            f"/api/workspaces/{rate_workspace_id}/diagnostic/next",
            json={},
        )
        assert rate_resp.status_code == 429

    # 504 timeout mapping
    timeout_user, timeout_headers = await create_test_user_and_headers(
        db_session, test_settings, email="learner4@example.com"
    )
    timeout_workspace_id = await _seed_chain_workspace(
        db_session, test_settings, fake_llm, owner_id=timeout_user.id
    )
    timeout_llm = _DiagnosticFakeLLMProvider(test_settings, exc=LLMTimeoutError("Timed out after 20s"))
    timeout_app = _build_app(db_session, test_settings, timeout_llm)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=timeout_app),
        base_url="http://testserver",
        headers=timeout_headers,
    ) as client:
        timeout_resp = await client.post(
            f"/api/workspaces/{timeout_workspace_id}/diagnostic/next",
            json={},
        )
        assert timeout_resp.status_code == 504
        assert "20s" in timeout_resp.json()["detail"]


async def test_diagnostic_reuses_unanswered_and_prefetches_in_background(test_settings) -> None:
    """POST /diagnostic/next should reuse existing unanswered questions and prefetch extras."""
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

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )

    graph_payload = SyllabusGraphPayload(
        title="Prefetch Course",
        nodes=[ConceptNodePayload(concept_key="base_node", name="Base Node")],
        edges=[],
    )
    fake_llm = _DiagnosticFakeLLMProvider(test_settings, graph_payload=graph_payload)

    async with session_factory() as seed_session:
        user, headers = await create_test_user_and_headers(
            seed_session, test_settings, email="prefetch@example.com"
        )
        workspace_id = await _seed_chain_workspace(
            seed_session, test_settings, fake_llm, owner_id=user.id
        )

    app = create_app(settings_override=test_settings)

    async def _override_db():
        async with session_factory() as req_session:
            yield req_session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_session_factory_dependency] = lambda: session_factory
    app.dependency_overrides[get_settings] = lambda: test_settings
    app.dependency_overrides[get_llm_dependency] = lambda: fake_llm

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
            headers=headers,
        ) as client:
            # First request: 1 synchronous generation + background prefetch of 2 extras = 3 total LLM calls
            first_resp = await client.post(
                f"/api/workspaces/{workspace_id}/diagnostic/next",
                json={},
            )
            assert first_resp.status_code == 200
            first_qid = first_resp.json()["question"]["question_id"]
            assert len(fake_llm.question_calls) == 1 + test_settings.diagnostic_prefetch_count
            assert all(
                call["thinking_budget"] == test_settings.gemini_diagnostic_thinking_budget
                for call in fake_llm.question_calls
            )

            # Verify 3 unanswered questions exist (1 served + 2 prefetched)
            async with session_factory() as check_session:
                rows = (
                    await check_session.execute(
                        select(DiagnosticQuestion).where(
                            DiagnosticQuestion.workspace_id == workspace_id,
                            DiagnosticQuestion.user_id == str(user.id),
                            DiagnosticQuestion.is_answered.is_(False),
                        )
                    )
                ).scalars().all()
                assert len(rows) == 1 + test_settings.diagnostic_prefetch_count

            # Second request without answering reuses the existing unanswered question with 0 extra LLM calls
            calls_before_second = len(fake_llm.question_calls)
            second_resp = await client.post(
                f"/api/workspaces/{workspace_id}/diagnostic/next",
                json={},
            )
            assert second_resp.status_code == 200
            assert second_resp.json()["question"]["question_id"] == first_qid
            assert len(fake_llm.question_calls) == calls_before_second

            # Answer first question, then request next -> serves prefetched question immediately!
            submit_resp = await client.post(
                f"/api/workspaces/{workspace_id}/diagnostic/submit",
                json={"question_id": first_qid, "user_answer": "Beta"},
            )
            assert submit_resp.status_code == 200

            third_resp = await client.post(
                f"/api/workspaces/{workspace_id}/diagnostic/next",
                json={},
            )
            assert third_resp.status_code == 200
            third_qid = third_resp.json()["question"]["question_id"]
            assert third_qid != first_qid
    finally:
        await engine.dispose()


async def test_strict_topic_lock_zero_cross_topic_leakage(test_settings) -> None:
    """Locked diagnostic requests never leak questions from other nodes (even with unmastered/remediation Qs)."""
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

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    graph_payload = SyllabusGraphPayload(
        title="Isolation Course",
        nodes=[
            ConceptNodePayload(concept_key="topic_a", name="Topic A"),
            ConceptNodePayload(concept_key="topic_b", name="Topic B"),
        ],
        edges=[
            PrerequisiteEdgePayload(
                source_key="topic_a",
                target_key="topic_b",
                weight=0.9,
                rationale="A precedes B",
            )
        ],
    )
    fake_llm = _DiagnosticFakeLLMProvider(test_settings, graph_payload=graph_payload)

    async with session_factory() as seed_session:
        user, headers = await create_test_user_and_headers(
            seed_session, test_settings, email="isolation@example.com"
        )
        workspace_id = await _seed_chain_workspace(
            seed_session, test_settings, fake_llm, owner_id=user.id
        )

    app = create_app(settings_override=test_settings)

    async def _override_db():
        async with session_factory() as req_session:
            yield req_session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_session_factory_dependency] = lambda: session_factory
    app.dependency_overrides[get_settings] = lambda: test_settings
    app.dependency_overrides[get_llm_dependency] = lambda: fake_llm

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
            headers=headers,
        ) as client:
            graph = (await client.get(f"/api/workspaces/{workspace_id}/graph")).json()
            nodes = {n["concept_key"]: n["id"] for n in graph["nodes"]}
            node_a_id = nodes["topic_a"]
            node_b_id = nodes["topic_b"]

            # Seed unanswered remediation + regular questions on Topic A, and 1 question on Topic B
            async with session_factory() as seed_q:
                seed_q.add_all(
                    [
                        DiagnosticQuestion(
                            workspace_id=workspace_id,
                            node_id=__import__("uuid").UUID(node_a_id),
                            user_id=str(user.id),
                            question_type="mcq",
                            question_text="Topic A remediation question",
                            options=["A", "B", "C", "D"],
                            correct_answer="A",
                            origin="remediation",
                            micro_explanation="Topic A only.",
                        ),
                        DiagnosticQuestion(
                            workspace_id=workspace_id,
                            node_id=__import__("uuid").UUID(node_a_id),
                            user_id=str(user.id),
                            question_type="mcq",
                            question_text="Topic A study pack question",
                            options=["A", "B", "C", "D"],
                            correct_answer="B",
                            origin="study_pack",
                            micro_explanation="Topic A only.",
                        ),
                        DiagnosticQuestion(
                            workspace_id=workspace_id,
                            node_id=__import__("uuid").UUID(node_b_id),
                            user_id=str(user.id),
                            question_type="mcq",
                            question_text="Topic B only question",
                            options=["A", "B", "C", "D"],
                            correct_answer="C",
                            origin="study_pack",
                            micro_explanation="Topic B only.",
                        ),
                    ]
                )
                await seed_q.commit()

            # Even if failed_node_id is passed alongside locked_node_id=Topic B, lock strictly wins!
            first = await client.post(
                f"/api/workspaces/{workspace_id}/diagnostic/next",
                json={
                    "locked_node_id": node_b_id,
                    "failed_node_id": node_a_id,
                    "question_type": "mcq",
                },
            )
            assert first.status_code == 200
            first_data = first.json()
            assert first_data["status"] == "ok"
            assert first_data["locked_node_id"] == node_b_id
            assert first_data["question"]["node_id"] == node_b_id
            assert first_data["question"]["question_text"] == "Topic B only question"
            q_b_id = first_data["question"]["question_id"]

            # Answer Topic B question correctly so Topic B has 0 unseen questions left
            sub = await client.post(
                f"/api/workspaces/{workspace_id}/diagnostic/submit",
                json={"question_id": q_b_id, "user_answer": "C"},
            )
            assert sub.status_code == 200

            # Request next on locked Topic B -> MUST return topic_exhausted (never Topic A's Qs!)
            exhausted = await client.post(
                f"/api/workspaces/{workspace_id}/diagnostic/next",
                json={
                    "locked_node_id": node_b_id,
                    "failed_node_id": node_a_id,
                    "question_type": "mcq",
                },
            )
            assert exhausted.status_code == 200
            exhausted_data = exhausted.json()
            assert exhausted_data["status"] == "topic_exhausted"
            assert exhausted_data["question"] is None
            assert exhausted_data["locked_node_id"] == node_b_id
    finally:
        await engine.dispose()
