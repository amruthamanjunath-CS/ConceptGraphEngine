"""Offline tests for cloud-synced cross-device AnswerDraft persistence and routes."""

from datetime import datetime, timezone
from uuid import uuid4

import httpx
from sqlalchemy import delete, func, select

from app.api.routes.workspaces import get_llm_dependency
from app.core.config import get_settings
from app.core.database import get_db_session
from app.core.llm import LLMProvider
from app.main import create_app
from app.models.answer_draft import AnswerDraft
from app.models.concept_node import ConceptNode
from app.models.diagnostic_question import DiagnosticQuestion
from app.models.workspace import Workspace
from app.schemas.workspace import WorkspaceBKTSettings
from tests.conftest import create_test_user_and_headers, make_test_settings


class _UnusedFakeLLM(LLMProvider):
    """Offline stub provider; draft tests never invoke external LLMs."""

    async def generate_structured(
        self,
        prompt_name: str,
        context: dict,
        response_model,
        thinking_budget: int | None = None,
        temperature: float | None = None,
    ):
        raise AssertionError(f"Unexpected LLM call in draft tests: {prompt_name}")


def _build_test_app(db_session, test_settings):
    app = create_app(settings_override=test_settings)

    async def _override_db():
        yield db_session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_settings] = lambda: test_settings
    app.dependency_overrides[get_llm_dependency] = lambda: _UnusedFakeLLM(test_settings)
    return app


async def _seed_workspace_and_question(
    db_session,
    test_settings,
    owner_id,
    title: str = "Draft Test Course",
    question_type: str = "long_answer",
) -> tuple[Workspace, DiagnosticQuestion]:
    bkt = WorkspaceBKTSettings.from_app_settings(test_settings)
    workspace = Workspace(
        owner_id=owner_id,
        title=title,
        source_filename="notes.pdf",
        settings=bkt.model_dump(),
    )
    db_session.add(workspace)
    await db_session.flush()

    node = ConceptNode(
        workspace_id=workspace.id,
        concept_key="core_concept",
        name="Core Concept",
        description="A synthetic test concept.",
    )
    db_session.add(node)
    await db_session.flush()

    question = DiagnosticQuestion(
        workspace_id=workspace.id,
        node_id=node.id,
        user_id=str(owner_id),
        question_type=question_type,
        question_text="Explain the core concept in your own words.",
        options=[],
        correct_answer="A concise explanation referencing key ideas.",
        accepted_answers=["A concise explanation referencing key ideas."],
        required_keywords=["concise", "key"],
        model_answer="A concise explanation referencing key ideas.",
        micro_explanation="Keep it clear and precise.",
    )
    db_session.add(question)
    await db_session.commit()
    await db_session.refresh(workspace)
    await db_session.refresh(question)
    return workspace, question


async def test_answer_draft_save_upsert_load_and_empty_delete(db_session, test_settings) -> None:
    """Verify full lifecycle: empty load, insert, upsert, whitespace-clear delete, explicit delete."""
    user, headers = await create_test_user_and_headers(
        db_session, test_settings, email="draft-owner@example.com"
    )
    workspace, question = await _seed_workspace_and_question(
        db_session, test_settings, owner_id=user.id
    )
    app = _build_test_app(db_session, test_settings)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
        headers=headers,
    ) as client:
        url = f"/api/diagnostic/questions/{question.id}/draft"

        # 1. Missing draft returns empty string with updated_at=None
        initial = await client.get(url)
        assert initial.status_code == 200
        assert initial.json() == {
            "question_id": str(question.id),
            "draft_text": "",
            "updated_at": None,
        }

        # 2. Save new draft
        first_save = await client.put(url, json={"draft_text": "First draft idea"})
        assert first_save.status_code == 200
        first_data = first_save.json()
        assert first_data["question_id"] == str(question.id)
        assert first_data["draft_text"] == "First draft idea"
        assert first_data["updated_at"] is not None

        # 3. Upsert updates the same row (unique constraint on user_id + question_id)
        second_save = await client.put(url, json={"draft_text": "Updated concise draft"})
        assert second_save.status_code == 200
        second_data = second_save.json()
        assert second_data["draft_text"] == "Updated concise draft"
        assert second_data["updated_at"] is not None

        count = (
            await db_session.execute(
                select(func.count(AnswerDraft.id)).where(
                    AnswerDraft.user_id == user.id,
                    AnswerDraft.workspace_id == workspace.id,
                    AnswerDraft.question_id == question.id,
                )
            )
        ).scalar_one()
        assert count == 1

        # 4. Reload returns latest persisted draft
        loaded = await client.get(url)
        assert loaded.status_code == 200
        assert loaded.json()["draft_text"] == "Updated concise draft"

        # 5. Putting whitespace-only text deletes the row
        cleared = await client.put(url, json={"draft_text": "   \n\t  "})
        assert cleared.status_code == 200
        assert cleared.json() == {
            "question_id": str(question.id),
            "draft_text": "",
            "updated_at": None,
        }
        remaining = (
            await db_session.execute(
                select(func.count(AnswerDraft.id)).where(
                    AnswerDraft.user_id == user.id,
                    AnswerDraft.question_id == question.id,
                )
            )
        ).scalar_one()
        assert remaining == 0

        # 6. Save again and delete explicitly via DELETE
        resave = await client.put(url, json={"draft_text": "Temp draft"})
        assert resave.status_code == 200
        deleted = await client.delete(url)
        assert deleted.status_code == 200
        assert deleted.json() == {"question_id": str(question.id), "deleted": True}

        deleted_again = await client.delete(url)
        assert deleted_again.status_code == 200
        assert deleted_again.json() == {"question_id": str(question.id), "deleted": False}


async def test_answer_draft_max_length_and_guest_auth(db_session) -> None:
    """Reject unauthenticated guest requests (401) and drafts over max_answer_draft_chars (422)."""
    limited_settings = make_test_settings(max_answer_draft_chars=120)
    user, headers = await create_test_user_and_headers(
        db_session, limited_settings, email="draft-limit@example.com"
    )
    _, question = await _seed_workspace_and_question(
        db_session, limited_settings, owner_id=user.id
    )
    app = _build_test_app(db_session, limited_settings)
    url = f"/api/diagnostic/questions/{question.id}/draft"

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as guest_client:
        assert (await guest_client.get(url)).status_code == 401
        assert (await guest_client.put(url, json={"draft_text": "guest"})).status_code == 401
        assert (await guest_client.delete(url)).status_code == 401

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
        headers=headers,
    ) as auth_client:
        too_long = "x" * (limited_settings.max_answer_draft_chars + 1)
        resp = await auth_client.put(url, json={"draft_text": too_long})
        assert resp.status_code == 422

        just_right = "x" * limited_settings.max_answer_draft_chars
        ok_resp = await auth_client.put(url, json={"draft_text": just_right})
        assert ok_resp.status_code == 200
        assert len(ok_resp.json()["draft_text"]) == limited_settings.max_answer_draft_chars


async def test_answer_draft_cross_user_and_workspace_isolation(db_session, test_settings) -> None:
    """User B cannot read, modify, or delete drafts for User A's question/workspace."""
    user_a, headers_a = await create_test_user_and_headers(
        db_session, test_settings, email="user-a@example.com"
    )
    user_b, headers_b = await create_test_user_and_headers(
        db_session, test_settings, email="user-b@example.com"
    )
    _, question_a = await _seed_workspace_and_question(
        db_session, test_settings, owner_id=user_a.id, title="User A Course"
    )
    _, question_b = await _seed_workspace_and_question(
        db_session, test_settings, owner_id=user_b.id, title="User B Course"
    )
    app = _build_test_app(db_session, test_settings)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        url_a = f"/api/diagnostic/questions/{question_a.id}/draft"
        url_b = f"/api/diagnostic/questions/{question_b.id}/draft"

        save_a = await client.put(url_a, json={"draft_text": "User A secret draft"}, headers=headers_a)
        assert save_a.status_code == 200

        # User B blocked from User A's question draft
        assert (await client.get(url_a, headers=headers_b)).status_code == 403
        assert (
            await client.put(url_a, json={"draft_text": "hijack"}, headers=headers_b)
        ).status_code == 403
        assert (await client.delete(url_a, headers=headers_b)).status_code == 403

        # User B's own question remains isolated and empty
        get_b = await client.get(url_b, headers=headers_b)
        assert get_b.status_code == 200
        assert get_b.json()["draft_text"] == ""

        # User A's draft is untouched
        get_a = await client.get(url_a, headers=headers_a)
        assert get_a.status_code == 200
        assert get_a.json()["draft_text"] == "User A secret draft"

        # Nonexistent question returns 404
        missing_url = f"/api/diagnostic/questions/{uuid4()}/draft"
        assert (await client.get(missing_url, headers=headers_a)).status_code == 404


async def test_answer_draft_auto_cleared_on_submit(db_session, test_settings) -> None:
    """Submitting a diagnostic answer deletes the user's draft in the same DB transaction."""
    user, headers = await create_test_user_and_headers(
        db_session, test_settings, email="submit-clear@example.com"
    )
    workspace, question = await _seed_workspace_and_question(
        db_session, test_settings, owner_id=user.id
    )
    app = _build_test_app(db_session, test_settings)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
        headers=headers,
    ) as client:
        draft_url = f"/api/diagnostic/questions/{question.id}/draft"
        save_resp = await client.put(draft_url, json={"draft_text": "Draft before submit"})
        assert save_resp.status_code == 200

        submit_resp = await client.post(
            f"/api/workspaces/{workspace.id}/diagnostic/submit",
            json={
                "question_id": str(question.id),
                "user_answer": "A concise answer covering key details.",
            },
        )
        assert submit_resp.status_code == 200
        assert submit_resp.json()["is_correct"] is True

        # Draft row should be deleted immediately after commit
        remaining = (
            await db_session.execute(
                select(func.count(AnswerDraft.id)).where(
                    AnswerDraft.user_id == user.id,
                    AnswerDraft.question_id == question.id,
                )
            )
        ).scalar_one()
        assert remaining == 0

        loaded = await client.get(draft_url)
        assert loaded.status_code == 200
        assert loaded.json()["draft_text"] == ""


async def test_answer_draft_cascade_deleted_with_workspace(db_session, test_settings) -> None:
    """Deleting a workspace cascades and removes associated AnswerDraft rows."""
    user, _ = await create_test_user_and_headers(
        db_session, test_settings, email="cascade-draft@example.com"
    )
    workspace, question = await _seed_workspace_and_question(
        db_session, test_settings, owner_id=user.id
    )
    draft = AnswerDraft(
        user_id=user.id,
        workspace_id=workspace.id,
        question_id=question.id,
        draft_text="Draft that must cascade delete",
        updated_at=datetime.now(timezone.utc),
    )
    db_session.add(draft)
    await db_session.commit()

    await db_session.execute(delete(Workspace).where(Workspace.id == workspace.id))
    await db_session.commit()

    remaining = (
        await db_session.execute(
            select(func.count(AnswerDraft.id)).where(AnswerDraft.workspace_id == workspace.id)
        )
    ).scalar_one()
    assert remaining == 0
