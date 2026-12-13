"""Route-level tests for POST /api/workspaces/{id}/diagnostic/next and /submit."""

from typing import Any
from uuid import uuid4

import httpx

from app.api.routes.workspaces import get_llm_dependency
from app.core.config import get_settings
from app.core.database import get_db_session
from app.core.llm import LLMRateLimitError, LLMProvider
from app.main import create_app
from app.schemas.diagnostic import GeneratedQuestionPayload
from app.schemas.graph import (
    ConceptNodePayload,
    PrerequisiteEdgePayload,
    SyllabusGraphPayload,
)
from app.services.graph_builder import ingest_syllabus
from tests.conftest import build_pdf_bytes


class _DiagnosticFakeLLMProvider(LLMProvider):
    """Fake LLM returning deterministic graph or question payloads without network calls."""

    def __init__(self, settings, graph_payload: SyllabusGraphPayload | None = None, exc: Exception | None = None):
        super().__init__(settings)
        self._graph_payload = graph_payload
        self._exc = exc
        self.question_calls: list[dict[str, Any]] = []

    async def generate_structured(self, prompt_name: str, context: dict[str, Any], response_model):
        if self._exc is not None:
            raise self._exc
        if prompt_name == "extract_graph":
            assert self._graph_payload is not None
            return response_model.model_validate(self._graph_payload.model_dump())
        if prompt_name == "generate_question":
            self.question_calls.append(context)
            payload = GeneratedQuestionPayload(
                question_type=context["target_question_type"],
                question_text=f"Check understanding of {context['concept_name']}",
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
        raise AssertionError(f"Unexpected prompt_name: {prompt_name}")


def _build_app(db_session, test_settings, llm_provider: LLMProvider):
    app = create_app(settings_override=test_settings)

    async def _override_db():
        yield db_session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_settings] = lambda: test_settings
    app.dependency_overrides[get_llm_dependency] = lambda: llm_provider
    return app


async def _seed_chain_workspace(db_session, test_settings, llm_provider: _DiagnosticFakeLLMProvider):
    pdf_bytes = build_pdf_bytes(["Topic A leads to Topic B leads to Topic C."])
    ingest_res = await ingest_syllabus(
        session=db_session,
        llm_provider=llm_provider,
        settings=test_settings,
        pdf_bytes=pdf_bytes,
        filename="chain.pdf",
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
    fake_llm = _DiagnosticFakeLLMProvider(test_settings, graph_payload=graph_payload)
    workspace_id = await _seed_chain_workspace(db_session, test_settings, fake_llm)
    app = _build_app(db_session, test_settings, fake_llm)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        graph_resp = await client.get(f"/api/workspaces/{workspace_id}/graph")
        nodes_by_key = {n["concept_key"]: n["id"] for n in graph_resp.json()["nodes"]}

        # Target downstream node_c directly and submit an incorrect answer
        next_resp = await client.post(
            f"/api/workspaces/{workspace_id}/diagnostic/next",
            json={"user_id": "learner-1", "target_node_id": nodes_by_key["node_c"]},
        )
        assert next_resp.status_code == 200
        next_data = next_resp.json()
        assert next_data["all_mastered"] is False
        assert next_data["question"]["concept_key"] == "node_c"
        assert "correct_answer" not in next_data["question"]

        q_id = next_data["question"]["question_id"]
        submit_wrong = await client.post(
            f"/api/workspaces/{workspace_id}/diagnostic/submit",
            json={"user_id": "learner-1", "question_id": q_id, "user_answer": "Alpha"},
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
            json={"user_id": "learner-1", "failed_node_id": nodes_by_key["node_c"]},
        )
        assert drill_resp.status_code == 200
        drill_data = drill_resp.json()
        assert drill_data["selection_reason"] == "root_gap_drilldown"
        assert drill_data["question"]["concept_key"] == "node_a"

        # Submitting same question twice returns 409 Conflict
        dup_resp = await client.post(
            f"/api/workspaces/{workspace_id}/diagnostic/submit",
            json={"user_id": "learner-1", "question_id": q_id, "user_answer": "Beta"},
        )
        assert dup_resp.status_code == 409

        # Wrong user_id returns 403 Forbidden
        drill_qid = drill_data["question"]["question_id"]
        wrong_user = await client.post(
            f"/api/workspaces/{workspace_id}/diagnostic/submit",
            json={"user_id": "other-user", "question_id": drill_qid, "user_answer": "Beta"},
        )
        assert wrong_user.status_code == 403

        # Correct answer on node_a increases mastery
        submit_right = await client.post(
            f"/api/workspaces/{workspace_id}/diagnostic/submit",
            json={"user_id": "learner-1", "question_id": drill_qid, "user_answer": "b"},
        )
        assert submit_right.status_code == 200
        right_data = submit_right.json()
        assert right_data["is_correct"] is True
        assert right_data["updated_p_mastery"] > right_data["previous_p_mastery"]
        assert right_data["root_gap"] is None
        assert right_data["root_gap_trace"] == []


async def test_diagnostic_all_mastered_and_error_statuses(db_session, test_settings) -> None:
    """Verify all_mastered=True once threshold reached and clean 404/429 error mappings."""
    graph_payload = SyllabusGraphPayload(
        title="Single Node",
        nodes=[ConceptNodePayload(concept_key="only_node", name="Only Node")],
        edges=[],
    )
    fake_llm = _DiagnosticFakeLLMProvider(test_settings, graph_payload=graph_payload)
    workspace_id = await _seed_chain_workspace(db_session, test_settings, fake_llm)
    app = _build_app(db_session, test_settings, fake_llm)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        # Answer correctly until mastery_threshold (0.85) is crossed (takes 2 steps from 0.25)
        answered = 0
        while True:
            nxt = await client.post(
                f"/api/workspaces/{workspace_id}/diagnostic/next",
                json={"user_id": "learner-2", "question_type": "short_answer"},
            )
            assert nxt.status_code == 200
            nxt_data = nxt.json()
            if nxt_data["all_mastered"]:
                done_resp = nxt_data
                break
            qid = nxt_data["question"]["question_id"]
            sub = await client.post(
                f"/api/workspaces/{workspace_id}/diagnostic/submit",
                json={"user_id": "learner-2", "question_id": qid, "user_answer": "beta"},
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
            json={"user_id": "learner-2"},
        )
        assert missing_ws.status_code == 404

        # Missing question -> 404
        missing_q = await client.post(
            f"/api/workspaces/{workspace_id}/diagnostic/submit",
            json={"user_id": "learner-2", "question_id": str(uuid4()), "user_answer": "x"},
        )
        assert missing_q.status_code == 404

    # 429 rate limit mapping
    rate_limited_llm = _DiagnosticFakeLLMProvider(test_settings, exc=LLMRateLimitError("429"))
    limited_app = _build_app(db_session, test_settings, rate_limited_llm)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=limited_app),
        base_url="http://testserver",
    ) as client:
        rate_resp = await client.post(
            f"/api/workspaces/{workspace_id}/diagnostic/next",
            json={"user_id": "learner-3"},
        )
        assert rate_resp.status_code == 429
