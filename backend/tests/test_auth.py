"""Unit and integration tests for JWT auth, password hashing, and workspace isolation."""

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
from app.core.llm import LLMProvider
from app.core.security import (
    TokenError,
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)
from app.main import create_app
from app.models import Base
from app.schemas.diagnostic import GeneratedQuestionPayload, StudyPackPayload
from app.schemas.graph import (
    ConceptNodePayload,
    PrerequisiteEdgePayload,
    SyllabusGraphPayload,
)
from tests.conftest import build_pdf_bytes, make_test_settings


class _AuthFakeLLMProvider(LLMProvider):
    """Deterministic fake LLM provider for auth and isolation tests."""

    def __init__(self, settings):
        super().__init__(settings)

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
                title="Private Course",
                nodes=[
                    ConceptNodePayload(concept_key="root_concept", name="Root Concept"),
                    ConceptNodePayload(concept_key="child_concept", name="Child Concept"),
                ],
                edges=[
                    PrerequisiteEdgePayload(
                        source_key="root_concept",
                        target_key="child_concept",
                        weight=0.9,
                        rationale="Root precedes child",
                    )
                ],
            )
            return response_model.model_validate(payload.model_dump())
        if prompt_name == "generate_question":
            payload = GeneratedQuestionPayload(
                question_type=context["target_question_type"],
                question_text="Private diagnostic question",
                options=["A", "B", "C", "D"],
                correct_answer="B",
                accepted_answers=["B"],
                micro_explanation="Private explanation",
            )
            return response_model.model_validate(payload.model_dump())
        if prompt_name == "generate_study_pack":
            pack = StudyPackPayload(
                notes_markdown=f"### {context['concept_name']}\nPrivate notes.",
                questions=[
                    GeneratedQuestionPayload(
                        question_type="mcq",
                        question_text=f"Private check on {context['concept_name']}",
                        options=["A", "B", "C", "D"],
                        correct_answer="B",
                        micro_explanation="Private explanation",
                    )
                ],
            )
            return response_model.model_validate(pack.model_dump())
        raise AssertionError(f"Unexpected prompt_name: {prompt_name}")


def _build_test_app(db_session, test_settings):
    app = create_app(settings_override=test_settings)

    async def _override_db():
        yield db_session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_settings] = lambda: test_settings
    app.dependency_overrides[get_llm_dependency] = lambda: _AuthFakeLLMProvider(test_settings)
    return app


def test_password_hash_and_verify() -> None:
    """Argon2 password hashing should verify matching passwords and reject mismatches."""
    hashed = hash_password("MySecurePass123!")
    assert hashed != "MySecurePass123!"
    assert verify_password("MySecurePass123!", hashed) is True
    assert verify_password("WrongPass!", hashed) is False


def test_jwt_create_and_decode_roundtrip(test_settings) -> None:
    """JWT tokens should roundtrip the user UUID and fail on wrong secret or expiry."""
    user_id = uuid4()
    token, expires_in = create_access_token(user_id, test_settings)
    assert expires_in == test_settings.jwt_expire_minutes * 60
    assert decode_access_token(token, test_settings) == user_id

    wrong_secret_settings = make_test_settings(
        jwt_secret_key="different-secret-key-with-at-least-32-bytes"
    )
    with pytest.raises(TokenError):
        decode_access_token(token, wrong_secret_settings)

    with pytest.raises(TokenError):
        decode_access_token("not-a-valid-jwt", test_settings)


async def test_register_duplicate_login_invalid_password_and_me(db_session, test_settings) -> None:
    """Verify full /api/auth lifecycle including 409 duplicate and 401 invalid credentials."""
    app = _build_test_app(db_session, test_settings)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        # Register new user
        reg_resp = await client.post(
            "/api/auth/register",
            json={
                "email": "Alice@Example.com",
                "full_name": "Alice Lovelace",
                "password": "Password123!",
            },
        )
        assert reg_resp.status_code == 201
        reg_data = reg_resp.json()
        assert reg_data["token_type"] == "bearer"
        assert reg_data["user"]["email"] == "alice@example.com"
        assert reg_data["user"]["full_name"] == "Alice Lovelace"
        assert "hashed_password" not in reg_data["user"]
        assert "password" not in reg_data["user"]
        alice_token = reg_data["access_token"]

        # Duplicate email (case-insensitive) -> 409 Conflict
        dup_resp = await client.post(
            "/api/auth/register",
            json={
                "email": "alice@example.com",
                "full_name": "Alice Duplicate",
                "password": "AnotherPassword123!",
            },
        )
        assert dup_resp.status_code == 409

        # Login with valid credentials -> 200 OK
        login_resp = await client.post(
            "/api/auth/login",
            json={"email": "ALICE@example.com", "password": "Password123!"},
        )
        assert login_resp.status_code == 200
        assert login_resp.json()["user"]["id"] == reg_data["user"]["id"]

        # Invalid password -> 401 Unauthorized
        bad_pw = await client.post(
            "/api/auth/login",
            json={"email": "alice@example.com", "password": "WrongPassword!"},
        )
        assert bad_pw.status_code == 401

        # Unknown email -> 401 Unauthorized
        unknown_email = await client.post(
            "/api/auth/login",
            json={"email": "nobody@example.com", "password": "Password123!"},
        )
        assert unknown_email.status_code == 401

        # /me with valid bearer token -> 200 OK
        me_resp = await client.get(
            "/api/auth/me",
            headers={"Authorization": f"Bearer {alice_token}"},
        )
        assert me_resp.status_code == 200
        assert me_resp.json()["email"] == "alice@example.com"

        # /me without token -> 401 Unauthorized
        unauth_me = await client.get("/api/auth/me")
        assert unauth_me.status_code == 401

        # /me with garbage token -> 401 Unauthorized
        bad_token_me = await client.get(
            "/api/auth/me",
            headers={"Authorization": "Bearer invalid.token.value"},
        )
        assert bad_token_me.status_code == 401


async def test_cross_user_workspace_isolation(test_settings) -> None:
    """User B must not list, read, modify, or run diagnostics on User A's workspace."""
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

    app = create_app(settings_override=test_settings)

    async def _override_db():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_workspaces_session_factory] = lambda: session_factory
    app.dependency_overrides[get_settings] = lambda: test_settings
    app.dependency_overrides[get_llm_dependency] = lambda: _AuthFakeLLMProvider(test_settings)
    pdf_bytes = build_pdf_bytes(["Root Concept leads to Child Concept."])

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            # Unauthenticated request to protected routes -> 401
            assert (await client.get("/api/workspaces")).status_code == 401

            alice = (
                await client.post(
                    "/api/auth/register",
                    json={
                        "email": "usera@example.com",
                        "full_name": "User A",
                        "password": "Password123!",
                    },
                )
            ).json()
            bob = (
                await client.post(
                    "/api/auth/register",
                    json={
                        "email": "userb@example.com",
                        "full_name": "User B",
                        "password": "Password123!",
                    },
                )
            ).json()
            alice_headers = {"Authorization": f"Bearer {alice['access_token']}"}
            bob_headers = {"Authorization": f"Bearer {bob['access_token']}"}

            # Alice ingests a workspace
            ingest_resp = await client.post(
                "/api/workspaces/ingest",
                headers=alice_headers,
                files={"file": ("private.pdf", pdf_bytes, "application/pdf")},
            )
            assert ingest_resp.status_code == 202
            ws_id = ingest_resp.json()["workspace_id"]

            # Alice gets a diagnostic question (from background study pack)
            q_resp = await client.post(
                f"/api/workspaces/{ws_id}/diagnostic/next",
                headers=alice_headers,
                json={},
            )
            assert q_resp.status_code == 200
            alice_question_id = q_resp.json()["question"]["question_id"]

            # Bob sees zero workspaces
            bob_list = await client.get("/api/workspaces", headers=bob_headers)
            assert bob_list.status_code == 200
            assert bob_list.json() == {"workspaces": []}

            # Bob gets 404 on all of Alice's workspace-scoped endpoints
            assert (
                await client.get(f"/api/workspaces/{ws_id}/graph", headers=bob_headers)
            ).status_code == 404
            assert (
                await client.get(f"/api/workspaces/{ws_id}/mastery", headers=bob_headers)
            ).status_code == 404
            assert (
                await client.patch(
                    f"/api/workspaces/{ws_id}/settings",
                    headers=bob_headers,
                    json={"p_init": 0.5},
                )
            ).status_code == 404
            assert (
                await client.post(
                    f"/api/workspaces/{ws_id}/diagnostic/next",
                    headers=bob_headers,
                    json={},
                )
            ).status_code == 404
            assert (
                await client.post(
                    f"/api/workspaces/{ws_id}/diagnostic/submit",
                    headers=bob_headers,
                    json={"question_id": alice_question_id, "user_answer": "B"},
                )
            ).status_code == 404
    finally:
        await engine.dispose()
