"""Async SQLAlchemy engine, session factory, and FastAPI dependency."""

from collections.abc import AsyncGenerator
from functools import lru_cache
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import get_settings

_ASYNC_PG_SCHEME = "postgresql+asyncpg"
_VALID_SSLMODES = frozenset({"allow", "prefer", "require", "verify-ca", "verify-full"})


def prepare_async_database_url(raw_url: str) -> tuple[str, dict[str, Any]]:
    """Normalize PostgreSQL URLs (including Neon SSL URLs) for SQLAlchemy + asyncpg.

    - Converts ``postgres://`` and ``postgresql://`` schemes to ``postgresql+asyncpg://``.
    - Translates libpq ``sslmode`` (and string ``ssl``) query parameters into asyncpg's
      ``connect_args["ssl"]`` argument so asyncpg does not reject unknown kwargs.
    - Strips ``channel_binding`` (added by Neon copy-paste URLs, unsupported by asyncpg).
    """
    cleaned = raw_url.strip()
    parts = urlsplit(cleaned)
    scheme = parts.scheme.lower()

    if scheme in {"postgres", "postgresql"}:
        scheme = _ASYNC_PG_SCHEME

    if scheme != _ASYNC_PG_SCHEME:
        return cleaned, {}

    connect_args: dict[str, Any] = {}
    remaining_params: list[tuple[str, str]] = []

    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        lower_key = key.lower()
        lower_val = value.strip().lower()

        if lower_key == "sslmode":
            if lower_val == "disable":
                connect_args["ssl"] = False
            elif lower_val in _VALID_SSLMODES:
                connect_args["ssl"] = lower_val
        elif lower_key == "ssl":
            if lower_val in {"false", "0", "disable", "no"}:
                connect_args["ssl"] = False
            elif lower_val in {"true", "1", "yes"}:
                connect_args["ssl"] = "require"
            elif lower_val in _VALID_SSLMODES:
                connect_args["ssl"] = lower_val
        elif lower_key == "channel_binding":
            # asyncpg does not accept libpq's channel_binding keyword argument.
            continue
        else:
            remaining_params.append((key, value))

    normalized_url = urlunsplit(
        (scheme, parts.netloc, parts.path, urlencode(remaining_params), parts.fragment)
    )
    return normalized_url, connect_args


@lru_cache
def get_engine() -> AsyncEngine:
    """Create and cache the async SQLAlchemy engine from configured DATABASE_URL."""
    settings = get_settings()
    database_url, connect_args = prepare_async_database_url(settings.database_url)
    return create_async_engine(
        database_url,
        pool_pre_ping=True,
        connect_args=connect_args,
    )


@lru_cache
def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """Create and cache the async session factory."""
    return async_sessionmaker(
        bind=get_engine(),
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )


async def get_db_session() -> AsyncGenerator[AsyncSession, None]:
    """Yield an async database session for request-scoped work."""
    session_factory = get_session_factory()
    async with session_factory() as session:
        yield session
