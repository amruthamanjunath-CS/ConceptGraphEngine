"""Shared pytest fixtures for offline async database and synthetic PDF testing."""

from collections.abc import AsyncGenerator
import os

# Populate required environment variables for test import isolation before loading app.main
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")
os.environ.setdefault("API_HOST", "127.0.0.1")
os.environ.setdefault("API_PORT", "8000")
os.environ.setdefault("CORS_ORIGINS", '["http://localhost:3000"]')
os.environ.setdefault("LLM_PROVIDER", "gemini")
os.environ.setdefault("GEMINI_API_KEY", "test-gemini-key")
os.environ.setdefault("GEMINI_MODEL", "gemini-4-hydrogen")

import pymupdf
import pytest
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import Settings
from app.models import Base


def make_test_settings(**overrides: object) -> Settings:
    """Create an isolated Settings object without reading host .env files."""
    base: dict[str, object] = {
        "database_url": "sqlite+aiosqlite:///:memory:",
        "api_host": "127.0.0.1",
        "api_port": 8000,
        "cors_origins": ["http://localhost:3000"],
        "llm_provider": "gemini",
        "gemini_api_key": "test-gemini-key",
        "gemini_model": "gemini-4-hydrogen",
        "ollama_base_url": "http://localhost:11434",
        "ollama_model": "test-ollama-model",
        "llm_max_retries": 3,
        "llm_backoff_base_seconds": 0.1,
        "llm_backoff_max_seconds": 1.0,
        "llm_timeout_seconds": 10.0,
    }
    base.update(overrides)
    return Settings(_env_file=None, **base)


def build_pdf_bytes(pages: list[str]) -> bytes:
    """Generate an in-memory PDF document from page text strings using PyMuPDF."""
    doc = pymupdf.open()
    try:
        for page_text in pages:
            page = doc.new_page()
            if page_text:
                page.insert_text((72, 72), page_text)
        return doc.tobytes()
    finally:
        doc.close()


@pytest.fixture
def test_settings() -> Settings:
    """Provide default isolated test Settings."""
    return make_test_settings()


@pytest.fixture
async def db_session() -> AsyncGenerator[AsyncSession, None]:
    """Provide an isolated in-memory async SQLite session with all tables created."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")

    @event.listens_for(engine.sync_engine, "connect")
    def _enable_sqlite_fks(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )
    async with session_factory() as session:
        yield session

    await engine.dispose()
