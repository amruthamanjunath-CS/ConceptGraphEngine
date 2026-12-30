"""Route-level tests for async 202 ingest, ingest-status, dedup, graph, mastery, and settings."""

import json
from typing import Any
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api.routes.workspaces import get_llm_dependency, get_workspaces_session_factory
from app.core.config import get_settings
from app.core.database import get_db_session
from app.core.llm import LLMError, LLMRateLimitError, LLMProvider
from app.main import create_app
from app.models import Base
from app.schemas.diagnostic import GeneratedQuestionPayload, StudyPackPayload
from app.schemas.graph import (
    ConceptNodePayload,
    PrerequisiteEdgePayload,
    SyllabusGraphPayload,
)
from tests.conftest import build_pdf_bytes, create_test_user_and_headers


class _RouteFakeLLMProvider(LLMProvider):
    """Configurable fake LLM provider for route integration tests."""

    def __init__(
        self,
        settings,
        payload: SyllabusGraphPayload | None = None,
        exc: Exception | None = None,
    ):
        super().__init__(settings)
        self._payload = payload
        self._exc = exc
        self.calls: list[tuple[str, float | None]] = []

    async def generate_structured(
        self,
        prompt_name: str,
        context: dict[str, Any],
        response_model,
        thinking_budget: int | None = None,
        temperature: float | None = None,
    ):
        self.calls.append((prompt_name, temperature))
        if self._exc is not None:
            raise self._exc
        if prompt_name == "extract_graph":
            assert self._payload is not None
            return response_model.model_validate(self._payload.model_dump())
        if prompt_name == "generate_study_pack":
            pack = StudyPackPayload(
                notes_markdown=f"### {context['concept_name']}\nGrounded summary notes.",
                questions=[
                    GeneratedQuestionPayload(
                        question_type="mcq",
                        question_text=f"MCQ for {context['concept_name']}?",
                        options=["Opt A", "Opt B", "Opt C", "Opt D"],
                        correct_answer="Opt B",
                        micro_explanation="Opt B is supported by the source chunk.",
                        source_page_range="p. 1",
                    )
                ],
            )
            return response_model.model_validate(pack.model_dump())
        raise AssertionError(f"Unexpected prompt_name: {prompt_name}")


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


async def test_health_endpoint(test_settings) -> None:
    """GET /health should return 200 OK."""
    engine = _make_shared_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    try:
        app = _build_test_app(session_factory, test_settings, _RouteFakeLLMProvider(test_settings))
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            response = await client.get("/health")
            assert response.status_code == 200
            assert response.json() == {"status": "ok"}
    finally:
        await engine.dispose()


async def test_ingest_202_poll_and_fetch_workspace_graph(test_settings) -> None:
    """POST /api/workspaces/ingest returns 202 and background pipeline completes DAG + study packs."""
    payload = SyllabusGraphPayload(
        title="Uploaded Course",
        nodes=[
            ConceptNodePayload(concept_key="base_skill", name="Base Skill", source_chunk_indices=[0]),
            ConceptNodePayload(concept_key="next_skill", name="Next Skill", source_chunk_indices=[0]),
        ],
        edges=[
            PrerequisiteEdgePayload(
                source_key="base_skill",
                target_key="next_skill",
                weight=0.8,
                rationale="Direct foundation",
            )
        ],
    )
    engine = _make_shared_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    fake_llm = _RouteFakeLLMProvider(test_settings, payload=payload)

    try:
        async with session_factory() as seed_session:
            _, headers = await create_test_user_and_headers(seed_session, test_settings)

        app = _build_test_app(session_factory, test_settings, fake_llm)
        pdf_bytes = build_pdf_bytes(["Week 1: Base Skill. Week 2: Next Skill."])

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
            headers=headers,
        ) as client:
            ingest_resp = await client.post(
                "/api/workspaces/ingest",
                files={"file": ("course.pdf", pdf_bytes, "application/pdf")},
                data={
                    "settings_json": json.dumps({"mastery_threshold": 0.9}),
                    "question_types_json": json.dumps(["mcq", "short_answer"]),
                },
            )
            assert ingest_resp.status_code == 202
            ingest_data = ingest_resp.json()
            assert ingest_data["ingest_status"] == "processing"
            assert ingest_data["reused_existing"] is False
            assert ingest_data["chunk_count"] >= 1
            assert ingest_data["enabled_question_types"] == ["mcq", "short_answer"]
            assert ingest_data["settings"]["mastery_threshold"] == 0.9

            workspace_id = ingest_data["workspace_id"]
            # BackgroundTasks awaited by ASGITransport: ingest-status should be completed
            status_resp = await client.get(f"/api/workspaces/{workspace_id}/ingest-status")
            assert status_resp.status_code == 200
            status_data = status_resp.json()
            assert status_data["ingest_status"] == "completed"
            assert status_data["ingest_progress"] == 100
            assert status_data["node_count"] == 2
            assert status_data["ready_node_count"] == 2

            # Verify extract_graph was invoked with temperature=0.0
            extract_calls = [temp for name, temp in fake_llm.calls if name == "extract_graph"]
            assert extract_calls == [test_settings.gemini_extraction_temperature]

            graph_resp = await client.get(f"/api/workspaces/{workspace_id}/graph")
            assert graph_resp.status_code == 200
            graph_data = graph_resp.json()
            assert graph_data["topological_order"] == ["base_skill", "next_skill"]
            assert len(graph_data["nodes"]) == 2
            assert len(graph_data["edges"]) == 1
            assert all(n["pack_status"] == "ready" for n in graph_data["nodes"])
            assert all(n["notes_markdown"] for n in graph_data["nodes"])
    finally:
        await engine.dispose()


@pytest.mark.parametrize(
    ("filename", "content_type", "body", "settings_json", "question_types_json", "expected_status"),
    [
        ("notes.txt", "text/plain", b"hello", None, None, 415),
        ("bad.pdf", "application/pdf", b"not-a-pdf", None, None, 422),
        ("ok.pdf", "application/pdf", None, "{invalid json", None, 422),
        ("ok.pdf", "application/pdf", None, None, "[]", 422),
        ("ok.pdf", "application/pdf", None, None, '["essay"]', 422),
    ],
)
async def test_ingest_sync_validation_errors(
    test_settings,
    filename: str,
    content_type: str,
    body: bytes | None,
    settings_json: str | None,
    question_types_json: str | None,
    expected_status: int,
) -> None:
    """POST /api/workspaces/ingest rejects invalid files, settings JSON, or formats immediately."""
    engine = _make_shared_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    try:
        async with session_factory() as seed_session:
            _, headers = await create_test_user_and_headers(seed_session, test_settings)

        app = _build_test_app(session_factory, test_settings, _RouteFakeLLMProvider(test_settings))
        file_bytes = body if body is not None else build_pdf_bytes(["Valid syllabus content"])
        form_data: dict[str, str] = {}
        if settings_json is not None:
            form_data["settings_json"] = settings_json
        if question_types_json is not None:
            form_data["question_types_json"] = question_types_json

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
            headers=headers,
        ) as client:
            resp = await client.post(
                "/api/workspaces/ingest",
                files={"file": (filename, file_bytes, content_type)},
                data=form_data,
            )
            assert resp.status_code == expected_status
    finally:
        await engine.dispose()


@pytest.mark.parametrize("llm_exc", [LLMRateLimitError("429"), LLMError("upstream fail")])
async def test_ingest_background_llm_failure_sets_failed_status(test_settings, llm_exc: Exception) -> None:
    """LLM failures in Stage 1 background worker mark ingest_status='failed' with ingest_error."""
    engine = _make_shared_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    try:
        async with session_factory() as seed_session:
            _, headers = await create_test_user_and_headers(seed_session, test_settings)

        app = _build_test_app(
            session_factory,
            test_settings,
            _RouteFakeLLMProvider(test_settings, exc=llm_exc),
        )
        pdf_bytes = build_pdf_bytes(["Valid syllabus content"])

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
            headers=headers,
        ) as client:
            resp = await client.post(
                "/api/workspaces/ingest",
                files={"file": ("ok.pdf", pdf_bytes, "application/pdf")},
            )
            assert resp.status_code == 202
            ws_id = resp.json()["workspace_id"]

            status_resp = await client.get(f"/api/workspaces/{ws_id}/ingest-status")
            assert status_resp.status_code == 200
            status_data = status_resp.json()
            assert status_data["ingest_status"] == "failed"
            assert status_data["ingest_error"] is not None
    finally:
        await engine.dispose()


async def test_get_missing_workspace_returns_404(test_settings) -> None:
    """GET /api/workspaces/{id}/graph should return 404 when workspace does not exist."""
    engine = _make_shared_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with session_factory() as seed_session:
            _, headers = await create_test_user_and_headers(seed_session, test_settings)
        app = _build_test_app(session_factory, test_settings, _RouteFakeLLMProvider(test_settings))
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
            headers=headers,
        ) as client:
            resp = await client.get(f"/api/workspaces/{uuid4()}/graph")
            assert resp.status_code == 404
    finally:
        await engine.dispose()


async def test_list_workspaces_mastery_and_patch_settings(test_settings) -> None:
    """Verify GET /workspaces, GET /{id}/mastery, and PATCH /{id}/settings behavior."""
    payload = SyllabusGraphPayload(
        title="BKT Course",
        nodes=[
            ConceptNodePayload(concept_key="alpha", name="Alpha"),
            ConceptNodePayload(concept_key="beta", name="Beta"),
        ],
        edges=[
            PrerequisiteEdgePayload(
                source_key="alpha",
                target_key="beta",
                weight=0.9,
                rationale="Alpha before Beta",
            )
        ],
    )
    engine = _make_shared_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    try:
        async with session_factory() as seed_session:
            user, headers = await create_test_user_and_headers(seed_session, test_settings)

        app = _build_test_app(
            session_factory,
            test_settings,
            _RouteFakeLLMProvider(test_settings, payload=payload),
        )
        pdf_bytes = build_pdf_bytes(["Alpha and Beta curriculum"])

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
            headers=headers,
        ) as client:
            empty_list = await client.get("/api/workspaces")
            assert empty_list.status_code == 200
            assert empty_list.json() == {"workspaces": []}

            ingest_resp = await client.post(
                "/api/workspaces/ingest",
                files={"file": ("bkt.pdf", pdf_bytes, "application/pdf")},
            )
            assert ingest_resp.status_code == 202
            workspace_id = ingest_resp.json()["workspace_id"]

            list_resp = await client.get("/api/workspaces")
            assert list_resp.status_code == 200
            workspaces = list_resp.json()["workspaces"]
            assert len(workspaces) == 1
            assert workspaces[0]["workspace_id"] == workspace_id
            assert workspaces[0]["node_count"] == 2
            assert workspaces[0]["edge_count"] == 1

            mastery_resp = await client.get(f"/api/workspaces/{workspace_id}/mastery")
            assert mastery_resp.status_code == 200
            mastery_data = mastery_resp.json()
            assert mastery_data["workspace_id"] == workspace_id
            assert mastery_data["user_id"] == str(user.id)
            assert len(mastery_data["nodes"]) == 2
            for node_entry in mastery_data["nodes"]:
                assert node_entry["p_mastery"] == test_settings.default_p_init
                assert node_entry["attempts"] == 0
                assert node_entry["mastered"] is False

            patch_resp = await client.patch(
                f"/api/workspaces/{workspace_id}/settings",
                json={"mastery_threshold": 0.2, "p_transit": 0.35},
            )
            assert patch_resp.status_code == 200
            patched = patch_resp.json()
            assert patched["workspace_id"] == workspace_id
            assert patched["settings"]["mastery_threshold"] == 0.2
            assert patched["settings"]["p_transit"] == 0.35
            assert patched["settings"]["p_init"] == test_settings.default_p_init

            graph_after = await client.get(f"/api/workspaces/{workspace_id}/graph")
            assert graph_after.status_code == 200
            assert graph_after.json()["settings"]["mastery_threshold"] == 0.2

            mastery_after = await client.get(f"/api/workspaces/{workspace_id}/mastery")
            assert mastery_after.status_code == 200
            assert all(n["mastered"] is True for n in mastery_after.json()["nodes"])

            invalid_patch = await client.patch(
                f"/api/workspaces/{workspace_id}/settings",
                json={"p_slip": 1.0},
            )
            assert invalid_patch.status_code == 422

            missing_id = uuid4()
            assert (await client.get(f"/api/workspaces/{missing_id}/mastery")).status_code == 404
            assert (
                await client.patch(
                    f"/api/workspaces/{missing_id}/settings",
                    json={"p_init": 0.5},
                )
            ).status_code == 404
    finally:
        await engine.dispose()


async def test_delete_workspace_owner_only_and_cascades_all_children(test_settings) -> None:
    """DELETE /api/workspaces/{id} enforces owner-only access (404/401) and cascades all child rows."""
    from uuid import UUID

    from sqlalchemy import func, select

    from app.models.concept_node import ConceptNode
    from app.models.diagnostic_question import DiagnosticQuestion
    from app.models.prerequisite_edge import PrerequisiteEdge
    from app.models.source_chunk import SourceChunk, concept_node_chunks
    from app.models.user_mastery import UserMastery
    from app.models.workspace import Workspace
    from app.models.workspace_settings import WorkspaceSettings

    engine = _make_shared_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)

    payload = SyllabusGraphPayload(
        title="Deletable Course",
        nodes=[
            ConceptNodePayload(concept_key="alpha", name="Alpha", source_chunk_indices=[0]),
            ConceptNodePayload(concept_key="beta", name="Beta", source_chunk_indices=[0]),
        ],
        edges=[
            PrerequisiteEdgePayload(
                source_key="alpha",
                target_key="beta",
                weight=0.8,
                rationale="Alpha precedes Beta",
            )
        ],
    )

    try:
        async with session_factory() as seed_session:
            owner, owner_headers = await create_test_user_and_headers(
                seed_session, test_settings, email="owner-del@example.com"
            )
            _other, other_headers = await create_test_user_and_headers(
                seed_session, test_settings, email="other-del@example.com"
            )

        app = _build_test_app(
            session_factory,
            test_settings,
            _RouteFakeLLMProvider(test_settings, payload=payload),
        )
        pdf_bytes = build_pdf_bytes(["Alpha and Beta syllabus content."])

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            ingest_resp = await client.post(
                "/api/workspaces/ingest",
                files={"file": ("del.pdf", pdf_bytes, "application/pdf")},
                headers=owner_headers,
            )
            assert ingest_resp.status_code == 202
            ws_id_str = ingest_resp.json()["workspace_id"]
            ws_id = UUID(ws_id_str)

            # Seed a UserMastery row so every single child table is populated
            async with session_factory() as seed_m:
                node = (
                    await seed_m.execute(
                        select(ConceptNode).where(ConceptNode.workspace_id == ws_id)
                    )
                ).scalars().first()
                assert node is not None
                seed_m.add(
                    UserMastery(
                        workspace_id=ws_id,
                        node_id=node.id,
                        user_id=str(owner.id),
                        p_mastery=0.65,
                        attempts=2,
                        correct_attempts=1,
                    )
                )
                await seed_m.commit()

            # Unauthenticated DELETE -> 401
            unauth = await client.delete(f"/api/workspaces/{ws_id_str}")
            assert unauth.status_code == 401

            # Non-owner DELETE -> 404 (must not delete owner's data)
            other_del = await client.delete(
                f"/api/workspaces/{ws_id_str}",
                headers=other_headers,
            )
            assert other_del.status_code == 404

            # Nonexistent workspace DELETE -> 404
            missing_del = await client.delete(
                f"/api/workspaces/{uuid4()}",
                headers=owner_headers,
            )
            assert missing_del.status_code == 404

            # Confirm data still exists before owner deletes
            async with session_factory() as check_before:
                assert (
                    await check_before.execute(
                        select(func.count(Workspace.id)).where(Workspace.id == ws_id)
                    )
                ).scalar_one() == 1
                assert (
                    await check_before.execute(
                        select(func.count(SourceChunk.id)).where(SourceChunk.workspace_id == ws_id)
                    )
                ).scalar_one() >= 1
                assert (
                    await check_before.execute(
                        select(func.count(ConceptNode.id)).where(ConceptNode.workspace_id == ws_id)
                    )
                ).scalar_one() == 2

            # Owner DELETE -> 200 and full cascade
            owner_del = await client.delete(
                f"/api/workspaces/{ws_id_str}",
                headers=owner_headers,
            )
            assert owner_del.status_code == 200
            assert owner_del.json() == {"workspace_id": ws_id_str, "deleted": True}

            async with session_factory() as check_after:
                for model in (
                    SourceChunk,
                    ConceptNode,
                    PrerequisiteEdge,
                    DiagnosticQuestion,
                    UserMastery,
                    WorkspaceSettings,
                ):
                    count = (
                        await check_after.execute(
                            select(func.count(model.id)).where(model.workspace_id == ws_id)
                        )
                    ).scalar_one()
                    assert count == 0, f"Expected 0 remaining {model.__tablename__} rows, got {count}"

                ws_count = (
                    await check_after.execute(
                        select(func.count(Workspace.id)).where(Workspace.id == ws_id)
                    )
                ).scalar_one()
                assert ws_count == 0

                join_count = (
                    await check_after.execute(select(func.count()).select_from(concept_node_chunks))
                ).scalar_one()
                assert join_count == 0
    finally:
        await engine.dispose()
