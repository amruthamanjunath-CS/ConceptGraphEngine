"""LLM provider abstraction with Gemini (Interactions API + 429 backoff) and Ollama fallback."""

from abc import ABC, abstractmethod
import asyncio
from collections.abc import Awaitable, Callable
from functools import lru_cache
import logging
from pathlib import Path
import random
import time
from typing import Any, TypeVar

from google import genai
from google.genai import _interactions as genai_interactions
from google.genai import errors as genai_errors
from google.genai import types as genai_types
import httpx
from pydantic import BaseModel, ValidationError

from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)


class LLMError(Exception):
    """Base exception raised by LLM providers."""


class LLMRateLimitError(LLMError):
    """Raised when an LLM provider exceeds retry attempts after 429 rate limits."""


class LLMTimeoutError(LLMError):
    """Raised when an LLM provider request exceeds LLM_TIMEOUT_SECONDS."""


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
        thinking_budget: int | None = None,
        temperature: float | None = None,
    ) -> T:
        """Execute a prompt and return a Pydantic-validated structured response."""

    async def extract_text_from_pdf_bytes(
        self,
        pdf_bytes: bytes,
        prompt_name: str,
        context: dict[str, Any],
        response_model: type[T],
    ) -> T:
        """Extract structured text from raw PDF bytes using multimodal document input."""
        raise LLMError("Scanned/image-only PDF reading is not supported by this LLM provider.")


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

    def _resolve_thinking_level(self, thinking_budget: int) -> str:
        """Map numeric thinking_budget to an Interactions API thinking_level string."""
        model_lower = self._model.lower()
        if thinking_budget == 0 and any(
            token in model_lower
            for token in ("flash-lite", "3.6-flash", "3-flash-preview", "robotics-er-2-preview")
        ):
            return "minimal"
        if thinking_budget == 0:
            return "low"
        return "medium"

    async def generate_structured(
        self,
        prompt_name: str,
        context: dict[str, Any],
        response_model: type[T],
        thinking_budget: int | None = None,
        temperature: float | None = None,
    ) -> T:
        """Call Gemini async API with JSON schema enforcement, thinking/temperature control, and 429 backoff."""
        t_start = time.perf_counter()
        prompt_text = self.render_prompt(prompt_name, context)
        response_format = {
            "type": "text",
            "mime_type": "application/json",
            "schema": response_model.model_json_schema(),
        }

        is_extraction_prompt = prompt_name in ("extract_graph", "extract_graph_syllabus")
        effective_temperature = (
            temperature
            if temperature is not None
            else (
                self._settings.gemini_extraction_temperature
                if is_extraction_prompt
                else None
            )
        )
        effective_budget = (
            thinking_budget
            if thinking_budget is not None
            else (
                self._settings.gemini_diagnostic_thinking_budget
                if not is_extraction_prompt
                else None
            )
        )
        use_generate_content_budget = (
            effective_budget is not None and "2.5" in self._model.lower()
        )
        generation_config: dict[str, Any] | None = None
        if not use_generate_content_budget:
            cfg: dict[str, Any] = {}
            if effective_budget is not None:
                cfg["thinking_level"] = self._resolve_thinking_level(effective_budget)
            if effective_temperature is not None:
                cfg["temperature"] = effective_temperature
            if cfg:
                generation_config = cfg

        last_rate_limit_error: Exception | None = None
        try:
            async with asyncio.timeout(self._settings.llm_timeout_seconds):
                for attempt in range(self._settings.llm_max_retries + 1):
                    t_attempt = time.perf_counter()
                    try:
                        if use_generate_content_budget:
                            gc_kwargs: dict[str, Any] = {
                                "response_mime_type": "application/json",
                                "response_schema": response_model,
                                "thinking_config": genai_types.ThinkingConfig(
                                    thinking_budget=effective_budget
                                ),
                            }
                            if effective_temperature is not None:
                                gc_kwargs["temperature"] = effective_temperature
                            response = await self._client.aio.models.generate_content(
                                model=self._model,
                                contents=prompt_text,
                                config=genai_types.GenerateContentConfig(**gc_kwargs),
                            )
                            raw_text = getattr(response, "text", None)
                        else:
                            create_kwargs: dict[str, Any] = {
                                "model": self._model,
                                "input": prompt_text,
                                "response_format": response_format,
                                "timeout": self._settings.llm_timeout_seconds,
                            }
                            if generation_config is not None:
                                create_kwargs["generation_config"] = generation_config
                            interaction = await self._client.aio.interactions.create(
                                **create_kwargs
                            )
                            raw_text = getattr(interaction, "output_text", None)
                    except genai_interactions.APITimeoutError as exc:
                        elapsed_ms = (time.perf_counter() - t_start) * 1000.0
                        logger.warning(
                            "GeminiProvider Interactions timeout model=%s prompt=%s prompt_chars=%d elapsed_ms=%.1f limit_s=%.1f",
                            self._model,
                            prompt_name,
                            len(prompt_text),
                            elapsed_ms,
                            self._settings.llm_timeout_seconds,
                        )
                        raise LLMTimeoutError(
                            f"Gemini API request timed out after {self._settings.llm_timeout_seconds:g}s."
                        ) from exc
                    except genai_interactions.APIConnectionError as exc:
                        if attempt < self._settings.llm_max_retries:
                            delay = self._compute_backoff_delay(attempt)
                            logger.warning(
                                "Gemini connection error on model=%s prompt=%s attempt=%d; retrying in %.2fs: %s",
                                self._model,
                                prompt_name,
                                attempt + 1,
                                delay,
                                exc,
                            )
                            await self._sleep(delay)
                            continue
                        raise LLMError(
                            "Gemini API connection failed after retries. Please check your network and try again."
                        ) from exc
                    except (genai_errors.APIError, genai_interactions.APIError) as exc:
                        status_code = getattr(exc, "code", None)
                        if status_code is None:
                            status_code = getattr(exc, "status_code", None)
                        if (
                            status_code == self.HTTP_TOO_MANY_REQUESTS
                            or isinstance(exc, genai_interactions.RateLimitError)
                        ):
                            last_rate_limit_error = exc
                            if attempt < self._settings.llm_max_retries:
                                delay = self._compute_backoff_delay(attempt)
                                logger.warning(
                                    "Gemini 429 rate limit on model=%s prompt=%s attempt=%d; retrying in %.2fs",
                                    self._model,
                                    prompt_name,
                                    attempt + 1,
                                    delay,
                                )
                                await self._sleep(delay)
                                continue
                            raise LLMRateLimitError(
                                "Gemini API rate limit (429) persisted after retries."
                            ) from exc
                        error_detail = getattr(exc, "message", None) or str(exc)
                        raise LLMError(
                            f"Gemini API error ({status_code}): {error_detail}"
                        ) from exc

                    if not raw_text:
                        raise LLMValidationError("Gemini interaction returned empty output_text.")
                    try:
                        parsed = response_model.model_validate_json(raw_text)
                        elapsed_ms = (time.perf_counter() - t_start) * 1000.0
                        attempt_ms = (time.perf_counter() - t_attempt) * 1000.0
                        logger.info(
                            "GeminiProvider model=%s prompt=%s thinking=%s attempt=%d attempt_ms=%.1f total_ms=%.1f",
                            self._model,
                            prompt_name,
                            generation_config.get("thinking_level")
                            if generation_config
                            else (f"budget:{effective_budget}" if use_generate_content_budget else "default"),
                            attempt + 1,
                            attempt_ms,
                            elapsed_ms,
                        )
                        return parsed
                    except ValidationError as exc:
                        raise LLMValidationError(
                            f"Gemini output failed Pydantic validation for {response_model.__name__}: {exc}"
                        ) from exc
        except TimeoutError as exc:
            elapsed_ms = (time.perf_counter() - t_start) * 1000.0
            logger.warning(
                "GeminiProvider timeout model=%s prompt=%s prompt_chars=%d elapsed_ms=%.1f limit_s=%.1f",
                self._model,
                prompt_name,
                len(prompt_text),
                elapsed_ms,
                self._settings.llm_timeout_seconds,
            )
            if last_rate_limit_error is not None:
                raise LLMRateLimitError(
                    f"Gemini API rate limit (429) exceeded timeout of {self._settings.llm_timeout_seconds:g}s."
                ) from last_rate_limit_error
            raise LLMTimeoutError(
                f"Gemini API request timed out after {self._settings.llm_timeout_seconds:g}s."
            ) from exc

        raise LLMRateLimitError(
            "Gemini API rate limit (429) persisted after retries."
        ) from last_rate_limit_error

    async def extract_text_from_pdf_bytes(
        self,
        pdf_bytes: bytes,
        prompt_name: str,
        context: dict[str, Any],
        response_model: type[T],
    ) -> T:
        """Read a scanned/image-only PDF via Gemini Part.from_bytes multimodal input."""
        t_start = time.perf_counter()
        prompt_text = self.render_prompt(prompt_name, context)
        pdf_part = genai_types.Part.from_bytes(
            data=pdf_bytes,
            mime_type="application/pdf",
        )
        gc_config = genai_types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=response_model,
            temperature=self._settings.gemini_extraction_temperature,
        )

        last_rate_limit_error: Exception | None = None
        try:
            async with asyncio.timeout(self._settings.llm_timeout_seconds):
                for attempt in range(self._settings.llm_max_retries + 1):
                    t_attempt = time.perf_counter()
                    try:
                        response = await self._client.aio.models.generate_content(
                            model=self._model,
                            contents=[pdf_part, prompt_text],
                            config=gc_config,
                        )
                        raw_text = getattr(response, "text", None)
                    except genai_interactions.APITimeoutError as exc:
                        raise LLMTimeoutError(
                            f"Gemini PDF reading request timed out after {self._settings.llm_timeout_seconds:g}s."
                        ) from exc
                    except genai_interactions.APIConnectionError as exc:
                        if attempt < self._settings.llm_max_retries:
                            delay = self._compute_backoff_delay(attempt)
                            logger.warning(
                                "Gemini PDF vision connection error model=%s prompt=%s attempt=%d; retrying in %.2fs: %s",
                                self._model,
                                prompt_name,
                                attempt + 1,
                                delay,
                                exc,
                            )
                            await self._sleep(delay)
                            continue
                        raise LLMError(
                            "Gemini API connection failed while reading the PDF. Please check your network and try again."
                        ) from exc
                    except (genai_errors.APIError, genai_interactions.APIError) as exc:
                        status_code = getattr(exc, "code", None)
                        if status_code is None:
                            status_code = getattr(exc, "status_code", None)
                        if (
                            status_code == self.HTTP_TOO_MANY_REQUESTS
                            or isinstance(exc, genai_interactions.RateLimitError)
                        ):
                            last_rate_limit_error = exc
                            if attempt < self._settings.llm_max_retries:
                                delay = self._compute_backoff_delay(attempt)
                                logger.warning(
                                    "Gemini 429 rate limit on PDF vision model=%s prompt=%s attempt=%d; retrying in %.2fs",
                                    self._model,
                                    prompt_name,
                                    attempt + 1,
                                    delay,
                                )
                                await self._sleep(delay)
                                continue
                            raise LLMRateLimitError(
                                "Gemini API rate limit (429) persisted while reading scanned PDF."
                            ) from exc
                        error_detail = getattr(exc, "message", None) or str(exc)
                        raise LLMError(
                            f"Gemini API error ({status_code}) while reading PDF: {error_detail}"
                        ) from exc

                    if not raw_text:
                        raise LLMValidationError(
                            "Gemini multimodal PDF reading returned empty text."
                        )
                    try:
                        parsed = response_model.model_validate_json(raw_text)
                        elapsed_ms = (time.perf_counter() - t_start) * 1000.0
                        attempt_ms = (time.perf_counter() - t_attempt) * 1000.0
                        logger.info(
                            "GeminiProvider PDF vision model=%s prompt=%s pdf_bytes=%d attempt=%d attempt_ms=%.1f total_ms=%.1f",
                            self._model,
                            prompt_name,
                            len(pdf_bytes),
                            attempt + 1,
                            attempt_ms,
                            elapsed_ms,
                        )
                        return parsed
                    except ValidationError as exc:
                        raise LLMValidationError(
                            f"Gemini PDF vision output failed Pydantic validation for {response_model.__name__}: {exc}"
                        ) from exc
        except TimeoutError as exc:
            if last_rate_limit_error is not None:
                raise LLMRateLimitError(
                    f"Gemini API rate limit (429) exceeded timeout of {self._settings.llm_timeout_seconds:g}s."
                ) from last_rate_limit_error
            raise LLMTimeoutError(
                f"Gemini PDF reading request timed out after {self._settings.llm_timeout_seconds:g}s."
            ) from exc

        raise LLMRateLimitError(
            "Gemini API rate limit (429) persisted while reading scanned PDF."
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
        thinking_budget: int | None = None,
        temperature: float | None = None,
    ) -> T:
        """Call Ollama /api/chat with JSON schema format and validate via Pydantic v2."""
        prompt_text = self.render_prompt(prompt_name, context)
        effective_temperature = (
            temperature
            if temperature is not None
            else (
                self._settings.gemini_extraction_temperature
                if prompt_name in ("extract_graph", "extract_graph_syllabus")
                else None
            )
        )
        payload: dict[str, Any] = {
            "model": self._model,
            "messages": [{"role": "user", "content": prompt_text}],
            "stream": False,
            "format": response_model.model_json_schema(),
        }
        if effective_temperature is not None:
            payload["options"] = {"temperature": effective_temperature}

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
        except httpx.TimeoutException as exc:
            raise LLMTimeoutError(
                f"Ollama request timed out after {self._settings.llm_timeout_seconds:g}s."
            ) from exc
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

    async def extract_text_from_pdf_bytes(
        self,
        pdf_bytes: bytes,
        prompt_name: str,
        context: dict[str, Any],
        response_model: type[T],
    ) -> T:
        """Ollama fallback does not support native multimodal PDF document reading."""
        raise LLMError(
            "Scanned/image-only PDF reading requires Gemini multimodal input (LLM_PROVIDER=gemini)."
        )


def get_llm_provider(settings: Settings | None = None) -> LLMProvider:
    """Instantiate the configured LLMProvider from application Settings."""
    resolved = settings or get_settings()
    if resolved.llm_provider == "gemini":
        return GeminiProvider(resolved)
    if resolved.llm_provider == "ollama":
        return OllamaProvider(resolved)
    raise ValueError(f"Unsupported LLM_PROVIDER: {resolved.llm_provider}")


@lru_cache
def get_cached_llm_provider() -> LLMProvider:
    """Return a cached LLMProvider reusing the underlying async HTTP connection pool."""
    return get_llm_provider(get_settings())
