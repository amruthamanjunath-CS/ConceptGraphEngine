"""Tests for the one-time scripts.claim_legacy_workspaces CLI helper."""

import pytest
from sqlalchemy import select

from app.models.workspace import Workspace
from scripts.claim_legacy_workspaces import claim_legacy_workspaces
from tests.conftest import create_test_user_and_headers


async def test_claim_legacy_workspaces_assigns_only_null_owners(db_session, test_settings) -> None:
    """Only workspaces with owner_id IS NULL should be reassigned to the target user."""
    alice, _ = await create_test_user_and_headers(
        db_session, test_settings, email="alice@example.com", full_name="Alice"
    )
    bob, _ = await create_test_user_and_headers(
        db_session, test_settings, email="bob@example.com", full_name="Bob"
    )

    legacy_1 = Workspace(owner_id=None, title="Legacy 1", source_filename="l1.pdf", settings={})
    legacy_2 = Workspace(owner_id=None, title="Legacy 2", source_filename="l2.pdf", settings={})
    bob_ws = Workspace(owner_id=bob.id, title="Bob WS", source_filename="b.pdf", settings={})
    db_session.add_all([legacy_1, legacy_2, bob_ws])
    await db_session.commit()

    # Dry run reports count without modifying rows
    user, dry_count = await claim_legacy_workspaces(
        db_session, email="ALICE@example.com", dry_run=True
    )
    assert user.id == alice.id
    assert dry_count == 2
    await db_session.refresh(legacy_1)
    assert legacy_1.owner_id is None

    # Actual run claims only the 2 NULL workspaces and leaves Bob's intact
    user, claimed_count = await claim_legacy_workspaces(db_session, email="  Alice@Example.com ")
    assert user.id == alice.id
    assert claimed_count == 2

    rows = {
        ws.title: ws.owner_id
        for ws in (await db_session.execute(select(Workspace))).scalars().all()
    }
    assert rows["Legacy 1"] == alice.id
    assert rows["Legacy 2"] == alice.id
    assert rows["Bob WS"] == bob.id

    # Re-running is idempotent and reports 0
    _, rerun_count = await claim_legacy_workspaces(db_session, email="alice@example.com")
    assert rerun_count == 0


async def test_claim_legacy_workspaces_errors_on_unknown_or_blank_email(db_session) -> None:
    """Missing user or blank email should raise ValueError cleanly."""
    with pytest.raises(ValueError, match="blank"):
        await claim_legacy_workspaces(db_session, email="   ")

    with pytest.raises(ValueError, match="No user found"):
        await claim_legacy_workspaces(db_session, email="missing@example.com")
