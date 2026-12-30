"""Tests for prompt loading, Gemini 429 exponential backoff, Ollama fallback, and validation."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

from google.genai import _interactions as genai_interactions
from google.genai import errors as genai_errors
import httpx
from pydantic import BaseModel
import pytest

from app.core.llm import (
    GeminiProvider,
    LLMError,
    LLMRateLimitError,
    LLMTimeoutError,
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
    assert mock_create.await_args.kwargs["generation_config"] == {"temperature": 0.0}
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
        assert body["options"] == {"temperature": 0.0}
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


async def test_gemini_provider_enforces_llm_timeout_seconds() -> None:
    """GeminiProvider should raise LLMTimeoutError or LLMRateLimitError when timeout expires."""
    settings = make_test_settings(llm_timeout_seconds=0.05, llm_max_retries=3)

    async def hanging_create(**_kwargs):
        await asyncio.sleep(1.0)

    fake_client = SimpleNamespace(
        aio=SimpleNamespace(interactions=SimpleNamespace(create=hanging_create))
    )
    provider = GeminiProvider(settings=settings, client=fake_client)

    with pytest.raises(LLMTimeoutError, match="timed out"):
        await provider.generate_structured(
            "extract_graph",
            {"title_hint": "Test", "syllabus_text": "Sample text"},
            SyllabusGraphPayload,
        )

    # When 429 occurs and backoff wait exceeds llm_timeout_seconds, raise LLMRateLimitError cleanly
    async def rate_limited_then_slow_sleep(delay: float) -> None:
        await asyncio.sleep(1.0)

    mock_rate_limited = AsyncMock(side_effect=_make_api_error(429))
    rate_client = SimpleNamespace(
        aio=SimpleNamespace(interactions=SimpleNamespace(create=mock_rate_limited))
    )
    rate_provider = GeminiProvider(
        settings=settings,
        client=rate_client,
        sleep_fn=rate_limited_then_slow_sleep,
    )
    with pytest.raises(LLMRateLimitError, match="exceeded timeout"):
        await rate_provider.generate_structured(
            "extract_graph",
            {"title_hint": "Test", "syllabus_text": "Sample text"},
            SyllabusGraphPayload,
        )


async def test_gemini_provider_applies_diagnostic_thinking_config() -> None:
    """Diagnostic question generation should disable/minimize thinking for fast Flash responses."""
    question_json = json.dumps(
        {
            "question_type": "mcq",
            "question_text": "What is 1+1?",
            "options": ["1", "2", "3", "4"],
            "correct_answer": "2",
            "accepted_answers": [],
            "micro_explanation": "1+1 equals 2.",
        }
    )
    from app.schemas.diagnostic import GeneratedQuestionPayload

    # 3.5 Flash-Lite via Interactions API -> thinking_level="minimal"
    lite_settings = make_test_settings(
        gemini_model="gemini-3.5-flash-lite",
        gemini_diagnostic_thinking_budget=0,
    )
    lite_create = AsyncMock(return_value=SimpleNamespace(output_text=question_json))
    lite_client = SimpleNamespace(
        aio=SimpleNamespace(interactions=SimpleNamespace(create=lite_create))
    )
    lite_provider = GeminiProvider(settings=lite_settings, client=lite_client)
    await lite_provider.generate_structured(
        "generate_question",
        {
            "concept_key": "k1",
            "concept_name": "K1",
            "concept_description": "Desc",
            "prerequisite_context": "None",
            "target_question_type": "mcq",
            "mcq_option_count": 4,
            "root_gap_context": "Test",
        },
        GeneratedQuestionPayload,
    )
    assert lite_create.await_args.kwargs["generation_config"] == {
        "thinking_level": "minimal"
    }

    # Any non-extract_graph prompt (e.g., grading/explanation) should also default to minimal thinking
    grading_prompt_dir = lite_settings.prompts_dir
    grade_create = AsyncMock(return_value=SimpleNamespace(output_text='{"label": "correct", "score": 1.0}'))
    grade_client = SimpleNamespace(
        aio=SimpleNamespace(interactions=SimpleNamespace(create=grade_create))
    )
    grade_provider = GeminiProvider(settings=lite_settings, client=grade_client)
    grade_provider.render_prompt = lambda _name, _ctx: "Grade short answer"  # type: ignore[method-assign]
    await grade_provider.generate_structured(
        "grade_short_answer",
        {"answer": "x"},
        _DummyOutput,
    )
    assert grade_create.await_args.kwargs["generation_config"] == {
        "thinking_level": "minimal"
    }
    assert grading_prompt_dir.exists()

    # 2.5 Flash via generate_content -> ThinkingConfig(thinking_budget=0)
    v25_settings = make_test_settings(
        gemini_model="gemini-2.5-flash",
        gemini_diagnostic_thinking_budget=0,
    )
    v25_generate = AsyncMock(return_value=SimpleNamespace(text=question_json))
    v25_client = SimpleNamespace(
        aio=SimpleNamespace(models=SimpleNamespace(generate_content=v25_generate))
    )
    v25_provider = GeminiProvider(settings=v25_settings, client=v25_client)
    await v25_provider.generate_structured(
        "generate_question",
        {
            "concept_key": "k1",
            "concept_name": "K1",
            "concept_description": "Desc",
            "prerequisite_context": "None",
            "target_question_type": "mcq",
            "mcq_option_count": 4,
            "root_gap_context": "Test",
        },
        GeneratedQuestionPayload,
    )
    v25_config = v25_generate.await_args.kwargs["config"]
    assert v25_config.thinking_config.thinking_budget == 0


async def test_gemini_provider_handles_interactions_connection_and_timeout_errors() -> None:
    """Interactions SDK APIConnectionError should retry, and APITimeoutError should map to LLMTimeoutError."""
    settings = make_test_settings(
        llm_max_retries=2,
        llm_backoff_base_seconds=0.1,
        llm_backoff_max_seconds=0.5,
    )
    sleep_calls: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleep_calls.append(delay)

    req = httpx.Request("POST", "https://generativelanguage.googleapis.com/v1beta/interactions")
    conn_err = genai_interactions.APIConnectionError(request=req)

    # Transient APIConnectionError succeeds on retry
    ok_create = AsyncMock(
        side_effect=[
            conn_err,
            SimpleNamespace(output_text='{"label": "recovered", "score": 1.0}'),
        ]
    )
    ok_client = SimpleNamespace(aio=SimpleNamespace(interactions=SimpleNamespace(create=ok_create)))
    provider = GeminiProvider(settings=settings, client=ok_client, sleep_fn=fake_sleep)
    provider.render_prompt = lambda _n, _c: "test"  # type: ignore[method-assign]
    result = await provider.generate_structured("generate_question", {}, _DummyOutput)
    assert result == _DummyOutput(label="recovered", score=1.0)
    assert ok_create.await_count == 2
    assert len(sleep_calls) == 1

    # Persistent APIConnectionError raises LLMError (502), not unhandled 500
    fail_create = AsyncMock(side_effect=conn_err)
    fail_client = SimpleNamespace(aio=SimpleNamespace(interactions=SimpleNamespace(create=fail_create)))
    fail_provider = GeminiProvider(settings=settings, client=fail_client, sleep_fn=fake_sleep)
    fail_provider.render_prompt = lambda _n, _c: "test"  # type: ignore[method-assign]
    with pytest.raises(LLMError, match="connection failed"):
        await fail_provider.generate_structured("generate_question", {}, _DummyOutput)
    assert fail_create.await_count == 3

    # Interactions APITimeoutError maps cleanly to LLMTimeoutError (504)
    timeout_err = genai_interactions.APITimeoutError(request=req)
    timeout_create = AsyncMock(side_effect=timeout_err)
    timeout_client = SimpleNamespace(
        aio=SimpleNamespace(interactions=SimpleNamespace(create=timeout_create))
    )
    timeout_provider = GeminiProvider(settings=settings, client=timeout_client, sleep_fn=fake_sleep)
    timeout_provider.render_prompt = lambda _n, _c: "test"  # type: ignore[method-assign]
    with pytest.raises(LLMTimeoutError, match="timed out"):
        await timeout_provider.generate_structured("generate_question", {}, _DummyOutput)
