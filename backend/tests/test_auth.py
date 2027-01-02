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


async def test_delete_account_password_verification_cascade_and_reregister(test_settings) -> None:
    """DELETE /api/auth/me checks password, cascades all owned data, isolates others, invalidates JWT, and frees email."""
    from uuid import UUID

    from sqlalchemy import func, select

    from app.models.concept_node import ConceptNode
    from app.models.diagnostic_question import DiagnosticQuestion
    from app.models.prerequisite_edge import PrerequisiteEdge
    from app.models.source_chunk import SourceChunk, concept_node_chunks
    from app.models.user import User
    from app.models.user_mastery import UserMastery
    from app.models.workspace import Workspace
    from app.models.workspace_settings import WorkspaceSettings

    # Confirm ORM FK uses ON DELETE CASCADE matching migration 0006
    owner_fks = list(Workspace.__table__.c.owner_id.foreign_keys)
    assert len(owner_fks) == 1
    assert owner_fks[0].ondelete == "CASCADE"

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

    alice_pdf = build_pdf_bytes(["Alice syllabus: Root Concept leads to Child Concept."])
    bob_pdf = build_pdf_bytes(["Bob syllabus: Completely separate course content."])

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            # Unauthenticated DELETE /api/auth/me -> 401
            unauth_del = await client.request(
                "DELETE", "/api/auth/me", json={"password": "Password123!"}
            )
            assert unauth_del.status_code == 401

            alice = (
                await client.post(
                    "/api/auth/register",
                    json={
                        "email": "alice-del@example.com",
                        "full_name": "Alice Delete",
                        "password": "AlicePassword123!",
                    },
                )
            ).json()
            bob = (
                await client.post(
                    "/api/auth/register",
                    json={
                        "email": "bob-keep@example.com",
                        "full_name": "Bob Keep",
                        "password": "BobPassword123!",
                    },
                )
            ).json()
            alice_id = UUID(alice["user"]["id"])
            bob_id = UUID(bob["user"]["id"])
            alice_headers = {"Authorization": f"Bearer {alice['access_token']}"}
            bob_headers = {"Authorization": f"Bearer {bob['access_token']}"}

            # Both users ingest a workspace
            alice_ingest = await client.post(
                "/api/workspaces/ingest",
                headers=alice_headers,
                files={"file": ("alice.pdf", alice_pdf, "application/pdf")},
            )
            assert alice_ingest.status_code == 202
            alice_ws_id = UUID(alice_ingest.json()["workspace_id"])

            bob_ingest = await client.post(
                "/api/workspaces/ingest",
                headers=bob_headers,
                files={"file": ("bob.pdf", bob_pdf, "application/pdf")},
            )
            assert bob_ingest.status_code == 202
            bob_ws_id = UUID(bob_ingest.json()["workspace_id"])

            # Seed UserMastery and concept_node_chunks links for both users
            from sqlalchemy.orm import selectinload

            async with session_factory() as seed_s:
                for uid, ws_id in ((alice_id, alice_ws_id), (bob_id, bob_ws_id)):
                    node = (
                        await seed_s.execute(
                            select(ConceptNode)
                            .where(ConceptNode.workspace_id == ws_id)
                            .options(selectinload(ConceptNode.source_chunks))
                        )
                    ).scalars().first()
                    chunk = (
                        await seed_s.execute(
                            select(SourceChunk).where(SourceChunk.workspace_id == ws_id)
                        )
                    ).scalars().first()
                    assert node is not None
                    assert chunk is not None
                    if chunk not in node.source_chunks:
                        node.source_chunks.append(chunk)
                    seed_s.add(
                        UserMastery(
                            workspace_id=ws_id,
                            node_id=node.id,
                            user_id=str(uid),
                            p_mastery=0.72,
                            attempts=3,
                            correct_attempts=2,
                        )
                    )
                await seed_s.commit()

            # Blank password -> 422
            blank_pw = await client.request(
                "DELETE",
                "/api/auth/me",
                headers=alice_headers,
                json={"password": ""},
            )
            assert blank_pw.status_code == 422

            # Wrong password -> 403 and account + workspace remain intact
            wrong_pw = await client.request(
                "DELETE",
                "/api/auth/me",
                headers=alice_headers,
                json={"password": "WrongPassword!"},
            )
            assert wrong_pw.status_code == 403
            assert (await client.get("/api/auth/me", headers=alice_headers)).status_code == 200

            async with session_factory() as check_before:
                assert (
                    await check_before.execute(select(func.count(User.id)).where(User.id == alice_id))
                ).scalar_one() == 1
                assert (
                    await check_before.execute(
                        select(func.count(Workspace.id)).where(Workspace.id == alice_ws_id)
                    )
                ).scalar_one() == 1

            # Correct password -> 200 and full cascade for Alice only
            ok_del = await client.request(
                "DELETE",
                "/api/auth/me",
                headers=alice_headers,
                json={"password": "AlicePassword123!"},
            )
            assert ok_del.status_code == 200
            assert ok_del.json() == {"deleted": True, "deleted_workspace_count": 1}

            async with session_factory() as check_after:
                # Alice user & workspace removed
                assert (
                    await check_after.execute(select(func.count(User.id)).where(User.id == alice_id))
                ).scalar_one() == 0
                assert (
                    await check_after.execute(
                        select(func.count(Workspace.id)).where(Workspace.id == alice_ws_id)
                    )
                ).scalar_one() == 0

                # Zero orphans across every workspace child table for Alice
                for model in (
                    SourceChunk,
                    ConceptNode,
                    PrerequisiteEdge,
                    DiagnosticQuestion,
                    UserMastery,
                    WorkspaceSettings,
                ):
                    alice_count = (
                        await check_after.execute(
                            select(func.count(model.id)).where(model.workspace_id == alice_ws_id)
                        )
                    ).scalar_one()
                    assert alice_count == 0, f"Orphan {model.__tablename__} rows remain for Alice: {alice_count}"

                # Zero mastery/question rows left keyed by Alice's user_id string
                assert (
                    await check_after.execute(
                        select(func.count(UserMastery.id)).where(UserMastery.user_id == str(alice_id))
                    )
                ).scalar_one() == 0
                assert (
                    await check_after.execute(
                        select(func.count(DiagnosticQuestion.id)).where(
                            DiagnosticQuestion.user_id == str(alice_id)
                        )
                    )
                ).scalar_one() == 0

                # Bob's user, workspace, and child rows are untouched
                assert (
                    await check_after.execute(select(func.count(User.id)).where(User.id == bob_id))
                ).scalar_one() == 1
                assert (
                    await check_after.execute(
                        select(func.count(Workspace.id)).where(Workspace.id == bob_ws_id)
                    )
                ).scalar_one() == 1
                for model in (
                    SourceChunk,
                    ConceptNode,
                    PrerequisiteEdge,
                    DiagnosticQuestion,
                    UserMastery,
                    WorkspaceSettings,
                ):
                    bob_count = (
                        await check_after.execute(
                            select(func.count(model.id)).where(model.workspace_id == bob_ws_id)
                        )
                    ).scalar_one()
                    assert bob_count >= 1, f"Expected Bob's {model.__tablename__} rows to remain"

                # Only Bob's concept_node_chunks link row remains (Alice's was removed)
                bob_node_ids = (
                    await check_after.execute(
                        select(ConceptNode.id).where(ConceptNode.workspace_id == bob_ws_id)
                    )
                ).scalars().all()
                total_join_count = (
                    await check_after.execute(select(func.count()).select_from(concept_node_chunks))
                ).scalar_one()
                bob_join_count = (
                    await check_after.execute(
                        select(func.count())
                        .select_from(concept_node_chunks)
                        .where(concept_node_chunks.c.concept_node_id.in_(bob_node_ids))
                    )
                ).scalar_one()
                assert bob_join_count >= 1
                assert total_join_count == bob_join_count

            # Alice's old JWT stops working immediately
            assert (await client.get("/api/auth/me", headers=alice_headers)).status_code == 401
            assert (await client.get("/api/workspaces", headers=alice_headers)).status_code == 401
            assert (
                await client.request(
                    "DELETE",
                    "/api/auth/me",
                    headers=alice_headers,
                    json={"password": "AlicePassword123!"},
                )
            ).status_code == 401

            # Bob's JWT still works cleanly
            assert (await client.get("/api/auth/me", headers=bob_headers)).status_code == 200

            # Alice's email can be re-registered cleanly with a brand new user ID and zero workspaces
            rereg_resp = await client.post(
                "/api/auth/register",
                json={
                    "email": "Alice-Del@Example.com",
                    "full_name": "Alice Reborn",
                    "password": "NewPassword456!",
                },
            )
            assert rereg_resp.status_code == 201
            rereg_data = rereg_resp.json()
            assert rereg_data["user"]["email"] == "alice-del@example.com"
            assert UUID(rereg_data["user"]["id"]) != alice_id
            new_headers = {"Authorization": f"Bearer {rereg_data['access_token']}"}
            assert (await client.get("/api/workspaces", headers=new_headers)).json() == {
                "workspaces": []
            }
    finally:
        await engine.dispose()


async def test_google_auth_unavailable_when_client_id_unset(db_session, test_settings) -> None:
    """POST /api/auth/google returns 503 when GOOGLE_CLIENT_ID is not configured."""
    app = _build_test_app(db_session, make_test_settings(google_client_id=None))

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        resp = await client.post("/api/auth/google", json={"credential": "fake-id-token"})
        assert resp.status_code == 503


async def test_google_auth_new_user_returning_user_and_delete_by_email(
    db_session, monkeypatch
) -> None:
    """Google OAuth creates user with hashed_password=None, reuses on return, blocks password login, and deletes by email."""
    from sqlalchemy import select

    from app.api.routes import auth as auth_routes
    from app.models.user import User

    google_settings = make_test_settings(google_client_id="test-client-id.apps.googleusercontent.com")
    app = _build_test_app(db_session, google_settings)

    def _fake_verify(token: str, _request, audience: str):
        assert audience == "test-client-id.apps.googleusercontent.com"
        if token == "valid-google-token":
            return {
                "email": "  Grace.Hopper@Example.COM ",
                "email_verified": True,
                "name": "Grace Hopper",
                "sub": "google-sub-123",
            }
        if token == "unverified-google-token":
            return {
                "email": "unverified@example.com",
                "email_verified": False,
                "name": "Unverified User",
                "sub": "google-sub-456",
            }
        raise ValueError("Invalid token")

    monkeypatch.setattr(auth_routes.id_token, "verify_oauth2_token", _fake_verify)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        # Invalid token -> 401
        bad = await client.post("/api/auth/google", json={"credential": "bad-token"})
        assert bad.status_code == 401

        # Unverified email -> 403
        unverified = await client.post(
            "/api/auth/google", json={"credential": "unverified-google-token"}
        )
        assert unverified.status_code == 403

        # New user created with normalized email and auth_provider="google"
        first = await client.post("/api/auth/google", json={"credential": "valid-google-token"})
        assert first.status_code == 200
        first_data = first.json()
        assert first_data["token_type"] == "bearer"
        assert first_data["user"]["email"] == "grace.hopper@example.com"
        assert first_data["user"]["full_name"] == "Grace Hopper"
        assert first_data["user"]["auth_provider"] == "google"
        google_headers = {"Authorization": f"Bearer {first_data['access_token']}"}

        # DB row has hashed_password=None and auth_provider="google"
        row = (
            await db_session.execute(select(User).where(User.email == "grace.hopper@example.com"))
        ).scalar_one()
        assert row.hashed_password is None
        assert row.auth_provider == "google"

        # Returning Google user gets the same user ID
        second = await client.post("/api/auth/google", json={"credential": "valid-google-token"})
        assert second.status_code == 200
        assert second.json()["user"]["id"] == first_data["user"]["id"]

        # Google-only account cannot log in with password
        pw_attempt = await client.post(
            "/api/auth/login",
            json={"email": "grace.hopper@example.com", "password": "any-password"},
        )
        assert pw_attempt.status_code == 401

        # DELETE /api/auth/me for Google account requires confirm_email
        missing_email = await client.request(
            "DELETE",
            "/api/auth/me",
            headers=google_headers,
            json={"password": "ignored"},
        )
        assert missing_email.status_code == 422

        wrong_email = await client.request(
            "DELETE",
            "/api/auth/me",
            headers=google_headers,
            json={"confirm_email": "someone.else@example.com"},
        )
        assert wrong_email.status_code == 403

        ok_del = await client.request(
            "DELETE",
            "/api/auth/me",
            headers=google_headers,
            json={"confirm_email": "  GRACE.HOPPER@EXAMPLE.COM "},
        )
        assert ok_del.status_code == 200
        assert ok_del.json() == {"deleted": True, "deleted_workspace_count": 0}
        assert (await client.get("/api/auth/me", headers=google_headers)).status_code == 401


async def test_google_auth_links_existing_local_user_and_case_insensitive_login(
    db_session, monkeypatch
) -> None:
    """Case-insensitive/trimmed email login works, and Google OAuth signs into existing local account."""
    from app.api.routes import auth as auth_routes

    google_settings = make_test_settings(google_client_id="test-client-id.apps.googleusercontent.com")
    app = _build_test_app(db_session, google_settings)

    def _fake_verify(token: str, _request, audience: str):
        assert audience == "test-client-id.apps.googleusercontent.com"
        return {
            "email": "Ada.Lovelace@Example.COM",
            "email_verified": True,
            "name": "Ada Google",
            "sub": "google-sub-ada",
        }

    monkeypatch.setattr(auth_routes.id_token, "verify_oauth2_token", _fake_verify)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        # Register with mixed case and surrounding spaces (mobile keyboard behavior)
        reg = await client.post(
            "/api/auth/register",
            json={
                "email": "  Ada.Lovelace@Example.com  ",
                "full_name": "Ada Lovelace",
                "password": "Password123!",
            },
        )
        assert reg.status_code == 201
        local_user = reg.json()["user"]
        assert local_user["email"] == "ada.lovelace@example.com"
        assert local_user["auth_provider"] == "local"

        # Login with different casing and spaces
        login_resp = await client.post(
            "/api/auth/login",
            json={
                "email": " ADA.LOVELACE@example.COM ",
                "password": "Password123!",
            },
        )
        assert login_resp.status_code == 200
        assert login_resp.json()["user"]["id"] == local_user["id"]

        # Google sign-in matches existing local user and preserves auth_provider="local"
        google_resp = await client.post(
            "/api/auth/google",
            json={"credential": "valid-ada-token"},
        )
        assert google_resp.status_code == 200
        assert google_resp.json()["user"]["id"] == local_user["id"]
        assert google_resp.json()["user"]["auth_provider"] == "local"

        # Local account still logs in with password
        login_after = await client.post(
            "/api/auth/login",
            json={"email": "ada.lovelace@example.com", "password": "Password123!"},
        )
        assert login_after.status_code == 200
