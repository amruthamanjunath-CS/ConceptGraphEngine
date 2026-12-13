"""LLM provider abstraction with Gemini (Interactions API + 429 backoff) and Ollama fallback."""

from abc import ABC, abstractmethod
import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path
import random
from typing import Any, TypeVar

from google import genai
from google.genai import errors as genai_errors
import httpx
from pydantic import BaseModel, ValidationError

from app.core.config import Settings, get_settings

T = TypeVar("T", bound=BaseModel)


class LLMError(Exception):
    """Base exception raised by LLM providers."""


class LLMRateLimitError(LLMError):
    """Raised when an LLM provider exceeds retry attempts after 429 rate limits."""


class LLMValidationError(LLMError):
    """Raised when an LLM response fails Pydantic v2 schema validation."""


def load_prompt(prompts_dir: Path, prompt_name: str, context: dict[str, Any]) -> str:
    """Load a Markdown prompt from prompts_dir and substitute {{key}} placeholders safely."""
    prompt_path = prompts_dir / f"{prompt_name}.md"
    if not prompt_path.is_file():
        raise FileNotFoundError(f"Prompt file not found: {prompt_path}")

    template = prompt_path.read_text(encoding="utf-8")
    rendered = template
    for key, value in context.items():
        rendered = rendered.replace(f"{{{{{key}}}}}", "" if value is None else str(value))
    return rendered


class LLMProvider(ABC):
    """Abstract interface for structured-output LLM providers."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def render_prompt(self, prompt_name: str, context: dict[str, Any]) -> str:
        """Render a named Markdown prompt from the configured prompts directory."""
        return load_prompt(self._settings.prompts_dir, prompt_name, context)

    @abstractmethod
    async def generate_structured(
        self,
        prompt_name: str,
        context: dict[str, Any],
        response_model: type[T],
    ) -> T:
        """Execute a prompt and return a Pydantic-validated structured response."""


class GeminiProvider(LLMProvider):
    """Gemini API provider using google-genai Interactions API with 429 exponential backoff."""

    HTTP_TOO_MANY_REQUESTS = 429
    EXPONENTIAL_BASE = 2

    def __init__(
        self,
        settings: Settings,
        client: genai.Client | None = None,
        sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        super().__init__(settings)
        if not settings.gemini_api_key or not settings.gemini_model:
            raise ValueError("GEMINI_API_KEY and GEMINI_MODEL must be configured for GeminiProvider.")
        self._model = settings.gemini_model
        self._client = client or genai.Client(api_key=settings.gemini_api_key)
        self._sleep = sleep_fn

    def _compute_backoff_delay(self, attempt: int) -> float:
        """Compute bounded exponential backoff with jitter for retry attempt index."""
        raw_delay = self._settings.llm_backoff_base_seconds * (self.EXPONENTIAL_BASE**attempt)
        capped = min(self._settings.llm_backoff_max_seconds, raw_delay)
        jitter = random.uniform(0.0, self._settings.llm_backoff_base_seconds)
        return min(self._settings.llm_backoff_max_seconds, capped + jitter)

    async def generate_structured(
        self,
        prompt_name: str,
        context: dict[str, Any],
        response_model: type[T],
    ) -> T:
        """Call Gemini Interactions API with JSON schema enforcement and 429 retry backoff."""
        prompt_text = self.render_prompt(prompt_name, context)
        response_format = {
            "type": "text",
            "mime_type": "application/json",
            "schema": response_model.model_json_schema(),
        }

        last_rate_limit_error: Exception | None = None
        for attempt in range(self._settings.llm_max_retries + 1):
            try:
                interaction = await self._client.aio.interactions.create(
                    model=self._model,
                    input=prompt_text,
                    response_format=response_format,
                )
            except genai_errors.APIError as exc:
                if getattr(exc, "code", None) == self.HTTP_TOO_MANY_REQUESTS:
                    last_rate_limit_error = exc
                    if attempt < self._settings.llm_max_retries:
                        await self._sleep(self._compute_backoff_delay(attempt))
                        continue
                    raise LLMRateLimitError(
                        "Gemini API rate limit (429) persisted after retries."
                    ) from exc
                raise LLMError(f"Gemini API error ({exc.code}): {exc.message}") from exc

            raw_text = getattr(interaction, "output_text", None)
            if not raw_text:
                raise LLMValidationError("Gemini interaction returned empty output_text.")
            try:
                return response_model.model_validate_json(raw_text)
            except ValidationError as exc:
                raise LLMValidationError(
                    f"Gemini output failed Pydantic validation for {response_model.__name__}: {exc}"
                ) from exc

        raise LLMRateLimitError(
            "Gemini API rate limit (429) persisted after retries."
        ) from last_rate_limit_error


class OllamaProvider(LLMProvider):
    """Local Ollama fallback provider enforcing JSON schema structured output."""

    def __init__(
        self,
        settings: Settings,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(settings)
        if not settings.ollama_base_url or not settings.ollama_model:
            raise ValueError(
                "OLLAMA_BASE_URL and OLLAMA_MODEL must be configured for OllamaProvider."
            )
        self._base_url = settings.ollama_base_url.rstrip("/")
        self._model = settings.ollama_model
        self._http_client = http_client

    async def generate_structured(
        self,
        prompt_name: str,
        context: dict[str, Any],
        response_model: type[T],
    ) -> T:
        """Call Ollama /api/chat with JSON schema format and validate via Pydantic v2."""
        prompt_text = self.render_prompt(prompt_name, context)
        payload = {
            "model": self._model,
            "messages": [{"role": "user", "content": prompt_text}],
            "stream": False,
            "format": response_model.model_json_schema(),
        }

        async def _post(client: httpx.AsyncClient) -> httpx.Response:
            return await client.post(
                f"{self._base_url}/api/chat",
                json=payload,
                timeout=self._settings.llm_timeout_seconds,
            )

        try:
            if self._http_client is not None:
                response = await _post(self._http_client)
            else:
                async with httpx.AsyncClient() as client:
                    response = await _post(client)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise LLMError(f"Ollama request failed: {exc}") from exc

        body = response.json()
        content = body.get("message", {}).get("content", "")
        if not content:
            raise LLMValidationError("Ollama response returned empty message content.")

        try:
            return response_model.model_validate_json(content)
        except ValidationError as exc:
            raise LLMValidationError(
                f"Ollama output failed Pydantic validation for {response_model.__name__}: {exc}"
            ) from exc


def get_llm_provider(settings: Settings | None = None) -> LLMProvider:
    """Instantiate the configured LLMProvider from application Settings."""
    resolved = settings or get_settings()
    if resolved.llm_provider == "gemini":
        return GeminiProvider(resolved)
    if resolved.llm_provider == "ollama":
        return OllamaProvider(resolved)
    raise ValueError(f"Unsupported LLM_PROVIDER: {resolved.llm_provider}")
