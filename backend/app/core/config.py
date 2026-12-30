"""Application configuration loaded strictly from environment variables via Pydantic BaseSettings."""

from functools import lru_cache
import json
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables and .env files."""

    model_config = SettingsConfigDict(
        env_file=("../.env", ".env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Database
    database_url: str

    # API Server & CORS
    api_host: str
    api_port: int = Field(ge=1, le=65535)
    cors_origins: list[str] = Field(min_length=1)

    # Authentication / JWT
    jwt_secret_key: str
    jwt_algorithm: str = Field(default="HS256")
    jwt_expire_minutes: int = Field(default=1440, gt=0)

    # LLM Provider
    llm_provider: Literal["gemini", "ollama"]
    gemini_api_key: str | None = None
    gemini_model: str | None = None
    ollama_base_url: str | None = None
    ollama_model: str | None = None

    # LLM Resilience & Timeouts
    llm_max_retries: int = Field(default=4, ge=0)
    llm_backoff_base_seconds: float = Field(default=1.0, gt=0.0)
    llm_backoff_max_seconds: float = Field(default=30.0, gt=0.0)
    llm_timeout_seconds: float = Field(default=35.0, gt=0.0)

    # Knowledge Tracing (BKT) Defaults
    default_p_init: float = Field(default=0.25, ge=0.0, le=1.0)
    default_p_transit: float = Field(default=0.15, ge=0.0, le=1.0)
    default_p_slip: float = Field(default=0.10, ge=0.0, lt=1.0)
    default_p_guess: float = Field(default=0.20, ge=0.0, lt=1.0)
    default_mastery_threshold: float = Field(default=0.85, gt=0.0, le=1.0)

    # Diagnostic Question Defaults
    default_question_type: Literal["mcq", "short_answer", "long_answer", "applied"] = Field(
        default="mcq"
    )
    default_enabled_question_types: list[
        Literal["mcq", "short_answer", "long_answer", "applied"]
    ] = Field(
        default_factory=lambda: ["mcq", "short_answer", "long_answer", "applied"],
        min_length=1,
    )
    default_mcq_options_count: int = Field(default=4, ge=2, le=6)
    diagnostic_prefetch_count: int = Field(default=2, ge=0, le=5)
    gemini_diagnostic_thinking_budget: int | None = Field(default=0, ge=0)
    gemini_extraction_temperature: float = Field(default=0.0, ge=0.0, le=2.0)

    # Study Pack Builder & Chunking
    source_chunk_max_chars: int = Field(default=4000, ge=500)
    study_pack_concurrency: int = Field(default=3, ge=1, le=10)
    study_pack_max_retries: int = Field(default=2, ge=0, le=5)
    study_pack_retry_backoff_seconds: float = Field(default=1.0, gt=0.0, le=30.0)
    max_questions_per_concept_safety_cap: int = Field(default=25, ge=4, le=100)
    remediation_max_previous_questions: int = Field(default=10, ge=1, le=50)

    # Keyword-First Grading Thresholds
    short_answer_keyword_pass_ratio: float = Field(default=0.6, gt=0.0, le=1.0)
    long_answer_keyword_pass_ratio: float = Field(default=0.55, gt=0.0, le=1.0)
    applied_keyword_pass_ratio: float = Field(default=0.55, gt=0.0, le=1.0)
    keyword_fuzzy_match_threshold: float = Field(default=0.82, gt=0.0, le=1.0)
    semantic_check_min_ratio: float = Field(default=0.35, ge=0.0, lt=1.0)
    partial_credit_min_ratio: float = Field(default=0.40, ge=0.0, lt=1.0)

    # Ingestion Limits
    max_pdf_upload_bytes: int = Field(default=20_971_520, gt=0)

    # Prompts Directory
    prompts_dir: Path = Field(
        default_factory=lambda: Path(__file__).resolve().parent.parent / "prompts"
    )

    @field_validator("jwt_secret_key")
    @classmethod
    def validate_jwt_secret_key(cls, value: str) -> str:
        """Ensure JWT_SECRET_KEY is configured and not blank."""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("JWT_SECRET_KEY must not be blank.")
        return cleaned

    @field_validator("default_enabled_question_types", mode="before")
    @classmethod
    def parse_enabled_question_types(cls, value: Any) -> list[str]:
        """Allow DEFAULT_ENABLED_QUESTION_TYPES as a JSON array or comma-separated string."""
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return []
            if stripped.startswith("["):
                parsed = json.loads(stripped)
                if not isinstance(parsed, list):
                    raise ValueError(
                        "DEFAULT_ENABLED_QUESTION_TYPES JSON value must be a list of formats."
                    )
                return [str(item).strip().lower() for item in parsed if str(item).strip()]
            return [item.strip().lower() for item in stripped.split(",") if item.strip()]
        if isinstance(value, list):
            return [str(item).strip().lower() for item in value if str(item).strip()]
        raise ValueError("DEFAULT_ENABLED_QUESTION_TYPES must be a list or comma-separated string.")

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, value: Any) -> list[str]:
        """Allow CORS_ORIGINS as either a JSON array or a comma-separated string."""
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return []
            if stripped.startswith("["):
                parsed = json.loads(stripped)
                if not isinstance(parsed, list):
                    raise ValueError("CORS_ORIGINS JSON value must be a list of origins.")
                return [str(origin).strip() for origin in parsed if str(origin).strip()]
            return [origin.strip() for origin in stripped.split(",") if origin.strip()]
        if isinstance(value, list):
            return [str(origin).strip() for origin in value if str(origin).strip()]
        raise ValueError("CORS_ORIGINS must be a list or comma-separated string.")

    @model_validator(mode="after")
    def validate_provider_requirements(self) -> "Settings":
        """Ensure required credentials/models exist for the selected LLM provider."""
        if self.llm_provider == "gemini":
            if not self.gemini_api_key:
                raise ValueError("GEMINI_API_KEY must be set when LLM_PROVIDER=gemini.")
            if not self.gemini_model:
                raise ValueError("GEMINI_MODEL must be set when LLM_PROVIDER=gemini.")
        elif self.llm_provider == "ollama":
            if not self.ollama_base_url:
                raise ValueError("OLLAMA_BASE_URL must be set when LLM_PROVIDER=ollama.")
            if not self.ollama_model:
                raise ValueError("OLLAMA_MODEL must be set when LLM_PROVIDER=ollama.")
        if self.llm_backoff_max_seconds < self.llm_backoff_base_seconds:
            raise ValueError("LLM_BACKOFF_MAX_SECONDS must be >= LLM_BACKOFF_BASE_SECONDS.")
        return self


@lru_cache
def get_settings() -> Settings:
    """Return cached Settings instance loaded from environment."""
    return Settings()
