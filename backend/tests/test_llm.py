"""Tests for prompt loading, Gemini 429 exponential backoff, Ollama fallback, and validation."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

from google.genai import errors as genai_errors
import httpx
from pydantic import BaseModel
import pytest

from app.core.llm import (
    GeminiProvider,
    LLMError,
    LLMRateLimitError,
    LLMValidationError,
    OllamaProvider,
    get_llm_provider,
    load_prompt,
)
from app.schemas.graph import SyllabusGraphPayload
from tests.conftest import make_test_settings


class _DummyOutput(BaseModel):
    label: str
    score: float


def _make_api_error(code: int, message: str = "rate limited") -> genai_errors.APIError:
    """Create a google.genai APIError instance with a specific HTTP status code."""
    return genai_errors.APIError(
        code=code,
        response_json={"error": {"message": message, "status": "RESOURCE_EXHAUSTED"}},
    )


def test_load_prompt_renders_safely_with_braces(test_settings) -> None:
    """Prompt loader should substitute {{placeholders}} without failing on curly braces in text."""
    rendered = load_prompt(
        test_settings.prompts_dir,
        "extract_graph",
        {"title_hint": "Course A", "syllabus_text": "Topic: {sets} and {maps}"},
    )
    assert "Course A" in rendered
    assert "Topic: {sets} and {maps}" in rendered


def test_load_prompt_missing_file_raises(test_settings) -> None:
    """Missing prompt Markdown file should raise FileNotFoundError."""
    with pytest.raises(FileNotFoundError):
        load_prompt(test_settings.prompts_dir, "nonexistent_prompt", {})


async def test_gemini_provider_retries_429_and_succeeds() -> None:
    """GeminiProvider should retry 429 rate limits with exponential backoff and return parsed model."""
    settings = make_test_settings(
        llm_max_retries=3,
        llm_backoff_base_seconds=0.5,
        llm_backoff_max_seconds=4.0,
    )
    sleep_calls: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleep_calls.append(delay)

    valid_payload = json.dumps(
        {
            "title": "Extracted Graph",
            "nodes": [{"concept_key": "node_a", "name": "Node A", "description": "First"}],
            "edges": [],
        }
    )
    mock_create = AsyncMock(
        side_effect=[
            _make_api_error(429),
            _make_api_error(429),
            SimpleNamespace(output_text=valid_payload),
        ]
    )
    fake_client = SimpleNamespace(aio=SimpleNamespace(interactions=SimpleNamespace(create=mock_create)))

    provider = GeminiProvider(settings=settings, client=fake_client, sleep_fn=fake_sleep)
    result = await provider.generate_structured(
        "extract_graph",
        {"title_hint": "Test", "syllabus_text": "Sample text"},
        SyllabusGraphPayload,
    )

    assert result.title == "Extracted Graph"
    assert len(result.nodes) == 1
    assert mock_create.await_count == 3
    assert len(sleep_calls) == 2
    assert sleep_calls[0] >= 0.5
    assert sleep_calls[1] >= 1.0


async def test_gemini_provider_exhausts_retries_on_persistent_429() -> None:
    """GeminiProvider should raise LLMRateLimitError once retries are exhausted."""
    settings = make_test_settings(llm_max_retries=2)
    sleep_calls: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleep_calls.append(delay)

    mock_create = AsyncMock(side_effect=_make_api_error(429))
    fake_client = SimpleNamespace(aio=SimpleNamespace(interactions=SimpleNamespace(create=mock_create)))
    provider = GeminiProvider(settings=settings, client=fake_client, sleep_fn=fake_sleep)

    with pytest.raises(LLMRateLimitError):
        await provider.generate_structured(
            "extract_graph",
            {"title_hint": "Test", "syllabus_text": "Sample text"},
            SyllabusGraphPayload,
        )

    assert mock_create.await_count == 3
    assert len(sleep_calls) == 2


async def test_gemini_provider_rejects_invalid_pydantic_output() -> None:
    """GeminiProvider should raise LLMValidationError on schema-mismatched JSON."""
    settings = make_test_settings()
    mock_create = AsyncMock(return_value=SimpleNamespace(output_text='{"wrong": "shape"}'))
    fake_client = SimpleNamespace(aio=SimpleNamespace(interactions=SimpleNamespace(create=mock_create)))
    provider = GeminiProvider(settings=settings, client=fake_client)

    with pytest.raises(LLMValidationError):
        await provider.generate_structured(
            "extract_graph",
            {"title_hint": "Test", "syllabus_text": "Sample text"},
            SyllabusGraphPayload,
        )


async def test_ollama_provider_structured_output_and_errors() -> None:
    """OllamaProvider should pass JSON schema format and validate response via Pydantic v2."""
    settings = make_test_settings(llm_provider="ollama")

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/chat"
        body = json.loads(request.content.decode("utf-8"))
        assert body["model"] == settings.ollama_model
        assert body["format"] == _DummyOutput.model_json_schema()
        return httpx.Response(
            200,
            json={"message": {"content": json.dumps({"label": "ok", "score": 0.9})}},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = OllamaProvider(settings=settings, http_client=client)
        result = await provider.generate_structured(
            "extract_graph",
            {"title_hint": "Test", "syllabus_text": "Sample"},
            _DummyOutput,
        )
        assert result == _DummyOutput(label="ok", score=0.9)

    def error_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "server failure"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(error_handler)) as client:
        provider = OllamaProvider(settings=settings, http_client=client)
        with pytest.raises(LLMError):
            await provider.generate_structured(
                "extract_graph",
                {"title_hint": "Test", "syllabus_text": "Sample"},
                _DummyOutput,
            )


def test_get_llm_provider_factory() -> None:
    """Factory should return GeminiProvider or OllamaProvider based on Settings."""
    gemini_provider = get_llm_provider(make_test_settings(llm_provider="gemini"))
    assert isinstance(gemini_provider, GeminiProvider)

    ollama_provider = get_llm_provider(make_test_settings(llm_provider="ollama"))
    assert isinstance(ollama_provider, OllamaProvider)
