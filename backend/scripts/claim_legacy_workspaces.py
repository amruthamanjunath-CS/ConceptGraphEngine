"""One-time CLI script to assign unclaimed (owner_id IS NULL) workspaces to an existing user.

Usage (from backend/):
    python -m scripts.claim_legacy_workspaces --email user@example.com
    python -m scripts.claim_legacy_workspaces --email user@example.com --dry-run
"""

import argparse
import asyncio
import sys

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_engine, get_session_factory
from app.models.user import User
from app.models.workspace import Workspace


async def claim_legacy_workspaces(
    session: AsyncSession,
    email: str,
    dry_run: bool = False,
) -> tuple[User, int]:
    """Assign all workspaces with owner_id IS NULL to the user matching email.

    Returns (user, affected_count). Does not commit when dry_run=True.
    Raises ValueError if the email is blank or no matching user exists.
    """
    normalized_email = email.strip().lower()
    if not normalized_email:
        raise ValueError("Email must not be blank.")

    user_result = await session.execute(select(User).where(User.email == normalized_email))
    user = user_result.scalar_one_or_none()
    if user is None:
        raise ValueError(f"No user found with email '{normalized_email}'. Register first.")

    count_result = await session.execute(
        select(func.count(Workspace.id)).where(Workspace.owner_id.is_(None))
    )
    unclaimed_count = int(count_result.scalar_one())

    if dry_run or unclaimed_count == 0:
        return user, unclaimed_count

    await session.execute(
        update(Workspace).where(Workspace.owner_id.is_(None)).values(owner_id=user.id)
    )
    await session.commit()
    return user, unclaimed_count


async def _run_cli(email: str, dry_run: bool) -> int:
    session_factory = get_session_factory()
    try:
        async with session_factory() as session:
            user, count = await claim_legacy_workspaces(
                session=session,
                email=email,
                dry_run=dry_run,
            )
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    finally:
        await get_engine().dispose()

    if count == 0:
        print("No unclaimed workspaces (owner_id IS NULL) found.")
    elif dry_run:
        print(
            f"[DRY RUN] Would assign {count} unclaimed workspace(s) "
            f"to {user.full_name} <{user.email}> ({user.id})."
        )
    else:
        print(
            f"Assigned {count} unclaimed workspace(s) "
            f"to {user.full_name} <{user.email}> ({user.id})."
        )
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Assign all legacy unclaimed workspaces (owner_id IS NULL) to an existing user."
    )
    parser.add_argument(
        "--email",
        required=True,
        help="Email address of the registered user who should own the legacy workspaces.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report how many workspaces would be claimed without modifying the database.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    return asyncio.run(_run_cli(email=args.email, dry_run=args.dry_run))


if __name__ == "__main__":
    raise SystemExit(main())
