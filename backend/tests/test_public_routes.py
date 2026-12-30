"""Integration tests for read-only Guest Preview Mode public routes and auth boundaries."""

from collections.abc import AsyncGenerator
from uuid import UUID, uuid4

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.routes.workspaces import get_llm_dependency
from app.core.config import Settings, get_settings
from app.core.database import get_db_session
from app.main import create_app
from app.models.concept_node import ConceptNode
from app.models.diagnostic_question import DiagnosticQuestion
from app.models.prerequisite_edge import PrerequisiteEdge
from app.models.user_mastery import UserMastery
from app.models.workspace import Workspace
from app.models.workspace_settings import WorkspaceSettings
from tests.conftest import build_pdf_bytes, create_test_user_and_headers


class _ForbiddenLLMProvider:
    """Stub LLM provider that fails the test immediately if invoked."""

    async def generate_structured(self, **_kwargs: object) -> object:
        raise AssertionError("Public guest routes must never invoke the LLM provider.")


async def _seed_workspace(
    session: AsyncSession,
    owner_id: UUID,
    title: str,
    is_public: bool,
    with_cached_question: bool = False,
) -> tuple[Workspace, ConceptNode, DiagnosticQuestion | None]:
    settings_dict = {
        "p_init": 0.2,
        "p_transit": 0.15,
        "p_slip": 0.1,
        "p_guess": 0.2,
        "mastery_threshold": 0.85,
    }
    ws = Workspace(
        owner_id=owner_id,
        title=title,
        source_filename=f"{title.lower().replace(' ', '_')}.pdf",
        is_public=is_public,
        settings=settings_dict,
    )
    session.add(ws)
    await session.flush()

    session.add(
        WorkspaceSettings(
            workspace_id=ws.id,
            p_init=0.2,
            p_transit=0.15,
            p_slip=0.1,
            p_guess=0.2,
            mastery_threshold=0.85,
        )
    )

    node_a = ConceptNode(
        workspace_id=ws.id,
        concept_key="concept_alpha",
        name="Concept Alpha",
        description="Foundational concept.",
        metadata_json={},
    )
    node_b = ConceptNode(
        workspace_id=ws.id,
        concept_key="concept_beta",
        name="Concept Beta",
        description="Builds on Alpha.",
        metadata_json={},
    )
    session.add_all([node_a, node_b])
    await session.flush()

    session.add(
        PrerequisiteEdge(
            workspace_id=ws.id,
            source_node_id=node_a.id,
            target_node_id=node_b.id,
            weight=0.9,
            rationale="Alpha precedes Beta.",
        )
    )

    question: DiagnosticQuestion | None = None
    if with_cached_question:
        question = DiagnosticQuestion(
            workspace_id=ws.id,
            node_id=node_b.id,
            user_id=str(owner_id),
            question_type="mcq",
            question_text="Which concept precedes Concept Beta?",
            options=["Concept Alpha", "Concept Gamma"],
            correct_answer="Concept Alpha",
            accepted_answers=[],
            micro_explanation="Concept Alpha is the direct prerequisite.",
        )
        session.add(question)

    await session.commit()
    await session.refresh(ws)
    await session.refresh(node_b)
    if question is not None:
        await session.refresh(question)
    return ws, node_b, question


def _make_client(
    db_session: AsyncSession,
    test_settings: Settings,
) -> AsyncClient:
    app = create_app(settings_override=test_settings)

    async def _override_db() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_settings] = lambda: test_settings
    app.dependency_overrides[get_llm_dependency] = lambda: _ForbiddenLLMProvider()
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver")


@pytest.mark.asyncio
async def test_owner_can_toggle_is_public_and_non_owner_cannot(
    db_session: AsyncSession,
    test_settings: Settings,
) -> None:
    owner, owner_headers = await create_test_user_and_headers(
        db_session, test_settings, email="owner-public@example.com"
    )
    _, other_headers = await create_test_user_and_headers(
        db_session, test_settings, email="other-public@example.com"
    )
    ws, _, _ = await _seed_workspace(db_session, owner.id, "Toggle Workspace", is_public=False)

    async with _make_client(db_session, test_settings) as client:
        # Non-owner cannot toggle visibility
        denied = await client.patch(
            f"/api/workspaces/{ws.id}/settings",
            json={"is_public": True},
            headers=other_headers,
        )
        assert denied.status_code == 404

        # Owner can enable public showcase
        enabled = await client.patch(
            f"/api/workspaces/{ws.id}/settings",
            json={"is_public": True},
            headers=owner_headers,
        )
        assert enabled.status_code == 200
        assert enabled.json()["is_public"] is True

        # Owner can disable public showcase
        disabled = await client.patch(
            f"/api/workspaces/{ws.id}/settings",
            json={"is_public": False},
            headers=owner_headers,
        )
        assert disabled.status_code == 200
        assert disabled.json()["is_public"] is False


@pytest.mark.asyncio
async def test_guest_can_view_public_graph_and_cannot_view_private(
    db_session: AsyncSession,
    test_settings: Settings,
) -> None:
    owner, _ = await create_test_user_and_headers(
        db_session, test_settings, email="showcase-owner@example.com"
    )
    public_ws, _, _ = await _seed_workspace(
        db_session, owner.id, "Public Graph", is_public=True, with_cached_question=True
    )
    private_ws, _, _ = await _seed_workspace(
        db_session, owner.id, "Private Graph", is_public=False, with_cached_question=True
    )

    async with _make_client(db_session, test_settings) as client:
        # List returns only public workspaces
        list_res = await client.get("/api/public/workspaces")
        assert list_res.status_code == 200
        items = list_res.json()["workspaces"]
        assert len(items) == 1
        assert items[0]["workspace_id"] == str(public_ws.id)
        assert items[0]["cached_question_count"] == 1
        assert "source_filename" not in items[0]

        # Public graph returns 200
        pub_graph = await client.get(f"/api/public/workspaces/{public_ws.id}/graph")
        assert pub_graph.status_code == 200
        body = pub_graph.json()
        assert body["workspace_id"] == str(public_ws.id)
        assert body["is_public"] is True
        assert body["source_filename"] == ""
        assert len(body["nodes"]) == 2
        assert len(body["edges"]) == 1

        # Private graph returns 404
        priv_graph = await client.get(f"/api/public/workspaces/{private_ws.id}/graph")
        assert priv_graph.status_code == 404

        # Non-existent workspace returns 404
        missing_graph = await client.get(f"/api/public/workspaces/{uuid4()}/graph")
        assert missing_graph.status_code == 404


@pytest.mark.asyncio
async def test_public_demo_question_is_read_only_and_never_calls_llm(
    db_session: AsyncSession,
    test_settings: Settings,
) -> None:
    owner, _ = await create_test_user_and_headers(
        db_session, test_settings, email="demo-owner@example.com"
    )
    public_ws, node_b, cached_q = await _seed_workspace(
        db_session, owner.id, "Demo Public", is_public=True, with_cached_question=True
    )
    empty_public_ws, _, _ = await _seed_workspace(
        db_session, owner.id, "Demo Empty", is_public=True, with_cached_question=False
    )
    private_ws, _, _ = await _seed_workspace(
        db_session, owner.id, "Demo Private", is_public=False, with_cached_question=True
    )
    assert cached_q is not None

    async with _make_client(db_session, test_settings) as client:
        # Cached question returned without LLM or DB writes
        res = await client.post(
            f"/api/public/workspaces/{public_ws.id}/demo-question",
            json={"target_node_id": str(node_b.id), "question_type": "mcq"},
        )
        assert res.status_code == 200
        data = res.json()
        assert data["has_question"] is True
        assert data["available_count"] == 1
        assert data["question"]["question_id"] == str(cached_q.id)
        assert data["question"]["correct_answer"] == "Concept Alpha"

        # Empty public workspace returns has_question=False (no mock data)
        empty_res = await client.post(
            f"/api/public/workspaces/{empty_public_ws.id}/demo-question",
            json={},
        )
        assert empty_res.status_code == 200
        assert empty_res.json()["has_question"] is False
        assert empty_res.json()["question"] is None

        # Private workspace returns 404
        priv_res = await client.post(
            f"/api/public/workspaces/{private_ws.id}/demo-question",
            json={},
        )
        assert priv_res.status_code == 404

    # Verify zero writes to user_mastery and cached question remains untouched
    mastery_count = (
        await db_session.execute(select(func.count(UserMastery.id)))
    ).scalar_one()
    assert mastery_count == 0
    await db_session.refresh(cached_q)
    assert cached_q.is_answered is False


@pytest.mark.asyncio
async def test_guests_cannot_call_private_or_write_routes(
    db_session: AsyncSession,
    test_settings: Settings,
) -> None:
    owner, _ = await create_test_user_and_headers(
        db_session, test_settings, email="auth-check@example.com"
    )
    public_ws, _, cached_q = await _seed_workspace(
        db_session, owner.id, "Auth Guard WS", is_public=True, with_cached_question=True
    )
    assert cached_q is not None
    pdf_bytes = build_pdf_bytes(["Sample syllabus content"])

    async with _make_client(db_session, test_settings) as client:
        assert (
            await client.post(
                "/api/workspaces/ingest",
                files={"file": ("syllabus.pdf", pdf_bytes, "application/pdf")},
            )
        ).status_code == 401
        assert (
            await client.patch(
                f"/api/workspaces/{public_ws.id}/settings",
                json={"is_public": False},
            )
        ).status_code == 401
        assert (await client.get("/api/workspaces")).status_code == 401
        assert (
            await client.get(f"/api/workspaces/{public_ws.id}/graph")
        ).status_code == 401
        assert (
            await client.get(f"/api/workspaces/{public_ws.id}/mastery")
        ).status_code == 401
        assert (
            await client.post(
                f"/api/workspaces/{public_ws.id}/diagnostic/next",
                json={},
            )
        ).status_code == 401
        assert (
            await client.post(
                f"/api/workspaces/{public_ws.id}/diagnostic/submit",
                json={"question_id": str(cached_q.id), "user_answer": "Concept Alpha"},
            )
        ).status_code == 401
