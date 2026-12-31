"""Unit tests for Neon / PostgreSQL async database URL normalization."""

from app.core.database import prepare_async_database_url


def test_neon_postgresql_url_normalized_for_asyncpg() -> None:
    """Neon postgresql:// URLs with sslmode and channel_binding should convert cleanly."""
    raw = (
        "postgresql://user:pass@ep-cool-name.us-east-2.aws.neon.tech/neondb"
        "?sslmode=require&channel_binding=require"
    )
    url, connect_args = prepare_async_database_url(raw)
    assert url == "postgresql+asyncpg://user:pass@ep-cool-name.us-east-2.aws.neon.tech/neondb"
    assert connect_args == {"ssl": "require"}


def test_postgres_alias_and_verify_full_sslmode() -> None:
    """postgres:// scheme and strict sslmode values should be preserved for asyncpg."""
    raw = "postgres://user:pass@db.example.com:5432/app?sslmode=verify-full&application_name=cge"
    url, connect_args = prepare_async_database_url(raw)
    assert url == "postgresql+asyncpg://user:pass@db.example.com:5432/app?application_name=cge"
    assert connect_args == {"ssl": "verify-full"}


def test_sslmode_disable_maps_to_false() -> None:
    """sslmode=disable should map to connect_args['ssl'] = False."""
    raw = "postgresql+asyncpg://user:pass@localhost:5432/app?sslmode=disable"
    url, connect_args = prepare_async_database_url(raw)
    assert url == "postgresql+asyncpg://user:pass@localhost:5432/app"
    assert connect_args == {"ssl": False}


def test_ssl_boolean_query_param_mapped_safely() -> None:
    """String ssl=true/false query params should map to asyncpg ssl connect_args."""
    url_true, args_true = prepare_async_database_url(
        "postgresql+asyncpg://user:pass@db.example.com/app?ssl=true"
    )
    assert url_true == "postgresql+asyncpg://user:pass@db.example.com/app"
    assert args_true == {"ssl": "require"}

    url_false, args_false = prepare_async_database_url(
        "postgresql+asyncpg://user:pass@localhost/app?ssl=false"
    )
    assert url_false == "postgresql+asyncpg://user:pass@localhost/app"
    assert args_false == {"ssl": False}


def test_sqlite_url_unchanged() -> None:
    """Non-PostgreSQL URLs (e.g. SQLite test fixtures) should pass through untouched."""
    raw = "sqlite+aiosqlite:///:memory:"
    url, connect_args = prepare_async_database_url(raw)
    assert url == raw
    assert connect_args == {}
