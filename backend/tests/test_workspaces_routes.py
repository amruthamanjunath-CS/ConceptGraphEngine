"""Route-level tests for POST /api/workspaces/ingest and GET /api/workspaces/{id}/graph."""

import json
from typing import Any
from uuid import uuid4

import httpx
import pytest

from app.api.routes.workspaces import get_llm_dependency
from app.core.config import get_settings
from app.core.database import get_db_session
from app.core.llm import LLMError, LLMRateLimitError, LLMProvider
from app.main import create_app
from app.schemas.graph import (
    ConceptNodePayload,
    PrerequisiteEdgePayload,
    SyllabusGraphPayload,
)
from tests.conftest import build_pdf_bytes


class _RouteFakeLLMProvider(LLMProvider):
    """Configurable fake LLM provider for route integration tests."""

    def __init__(self, settings, payload: SyllabusGraphPayload | None = None, exc: Exception | None = None):
        super().__init__(settings)
        self._payload = payload
        self._exc = exc

    async def generate_structured(self, prompt_name: str, context: dict[str, Any], response_model):
        if self._exc is not None:
            raise self._exc
        assert self._payload is not None
        return response_model.model_validate(self._payload.model_dump())


def _build_test_app(db_session, test_settings, llm_provider: LLMProvider):
    app = create_app(settings_override=test_settings)

    async def _override_db():
        yield db_session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_settings] = lambda: test_settings
    app.dependency_overrides[get_llm_dependency] = lambda: llm_provider
    return app


async def test_health_endpoint(db_session, test_settings) -> None:
    """GET /health should return 200 OK."""
    llm = _RouteFakeLLMProvider(test_settings)
    app = _build_test_app(db_session, test_settings, llm)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        response = await client.get("/health")
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}


async def test_ingest_and_fetch_workspace_graph(db_session, test_settings) -> None:
    """POST /api/workspaces/ingest should persist a DAG and GET /{id}/graph should return it."""
    payload = SyllabusGraphPayload(
        title="Uploaded Course",
        nodes=[
            ConceptNodePayload(concept_key="base_skill", name="Base Skill"),
            ConceptNodePayload(concept_key="next_skill", name="Next Skill"),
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
    app = _build_test_app(db_session, test_settings, _RouteFakeLLMProvider(test_settings, payload=payload))
    pdf_bytes = build_pdf_bytes(["Week 1: Base Skill. Week 2: Next Skill."])

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        ingest_resp = await client.post(
            "/api/workspaces/ingest",
            files={"file": ("course.pdf", pdf_bytes, "application/pdf")},
            data={"settings_json": json.dumps({"mastery_threshold": 0.9})},
        )
        assert ingest_resp.status_code == 201
        ingest_data = ingest_resp.json()
        assert ingest_data["node_count"] == 2
        assert ingest_data["edge_count"] == 1
        assert ingest_data["settings"]["mastery_threshold"] == 0.9

        workspace_id = ingest_data["workspace_id"]
        graph_resp = await client.get(f"/api/workspaces/{workspace_id}/graph")
        assert graph_resp.status_code == 200
        graph_data = graph_resp.json()
        assert graph_data["topological_order"] == ["base_skill", "next_skill"]
        assert len(graph_data["nodes"]) == 2
        assert len(graph_data["edges"]) == 1


@pytest.mark.parametrize(
    ("filename", "content_type", "body", "settings_json", "llm_exc", "expected_status"),
    [
        ("notes.txt", "text/plain", b"hello", None, None, 415),
        ("bad.pdf", "application/pdf", b"not-a-pdf", None, None, 422),
        ("ok.pdf", "application/pdf", None, "{invalid json", None, 422),
        ("ok.pdf", "application/pdf", None, None, LLMRateLimitError("429"), 429),
        ("ok.pdf", "application/pdf", None, None, LLMError("upstream fail"), 502),
    ],
)
async def test_ingest_error_responses(
    db_session,
    test_settings,
    filename: str,
    content_type: str,
    body: bytes | None,
    settings_json: str | None,
    llm_exc: Exception | None,
    expected_status: int,
) -> None:
    """POST /api/workspaces/ingest should map validation and LLM failures to clean HTTP statuses."""
    payload = SyllabusGraphPayload(
        title="Fallback",
        nodes=[ConceptNodePayload(concept_key="a", name="A")],
        edges=[],
    )
    app = _build_test_app(
        db_session,
        test_settings,
        _RouteFakeLLMProvider(test_settings, payload=payload, exc=llm_exc),
    )
    file_bytes = body if body is not None else build_pdf_bytes(["Valid syllabus content"])
    form_data = {"settings_json": settings_json} if settings_json is not None else {}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        resp = await client.post(
            "/api/workspaces/ingest",
            files={"file": (filename, file_bytes, content_type)},
            data=form_data,
        )
        assert resp.status_code == expected_status


async def test_get_missing_workspace_returns_404(db_session, test_settings) -> None:
    """GET /api/workspaces/{id}/graph should return 404 when workspace does not exist."""
    app = _build_test_app(db_session, test_settings, _RouteFakeLLMProvider(test_settings))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        resp = await client.get(f"/api/workspaces/{uuid4()}/graph")
        assert resp.status_code == 404
