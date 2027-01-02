"""Tests for Pydantic BaseSettings configuration and BKT workspace settings."""

from pydantic import ValidationError
import pytest

from app.core.config import Settings
from app.schemas.workspace import WorkspaceBKTSettings, WorkspaceBKTSettingsOverride
from tests.conftest import make_test_settings


def test_cors_origins_parses_comma_separated_and_json() -> None:
    """CORS_ORIGINS should accept both comma-separated strings and JSON arrays."""
    csv_settings = make_test_settings(
        cors_origins="http://localhost:3000/, https://app.example.com/"
    )
    assert csv_settings.cors_origins == ["http://localhost:3000", "https://app.example.com"]

    json_settings = make_test_settings(cors_origins='["http://localhost:3000/"]')
    assert json_settings.cors_origins == ["http://localhost:3000"]


def test_provider_validation_requires_provider_specific_fields() -> None:
    """Missing Gemini or Ollama credentials/models should raise ValidationError."""
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            database_url="sqlite+aiosqlite:///:memory:",
            api_host="127.0.0.1",
            api_port=8000,
            cors_origins=["http://localhost:3000"],
            llm_provider="gemini",
            gemini_api_key=None,
            gemini_model="gemini-4-hydrogen",
            jwt_secret_key="test-secret",
        )

    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            database_url="sqlite+aiosqlite:///:memory:",
            api_host="127.0.0.1",
            api_port=8000,
            cors_origins=["http://localhost:3000"],
            llm_provider="ollama",
            ollama_base_url=None,
            ollama_model="llama3.1",
            jwt_secret_key="test-secret",
        )


def test_workspace_bkt_settings_defaults_and_override(test_settings: Settings) -> None:
    """WorkspaceBKTSettings should inherit defaults from config.py and apply partial overrides."""
    defaults = WorkspaceBKTSettings.from_app_settings(test_settings)
    assert defaults.p_init == test_settings.default_p_init
    assert defaults.p_transit == test_settings.default_p_transit
    assert defaults.p_slip == test_settings.default_p_slip
    assert defaults.p_guess == test_settings.default_p_guess
    assert defaults.mastery_threshold == test_settings.default_mastery_threshold

    override = WorkspaceBKTSettingsOverride(p_init=0.4, mastery_threshold=0.9)
    resolved = override.resolve(test_settings)
    assert resolved.p_init == 0.4
    assert resolved.mastery_threshold == 0.9
    assert resolved.p_transit == test_settings.default_p_transit


def test_default_llm_timeout_and_prefetch_config(test_settings: Settings) -> None:
    """Default LLM timeout should be 35s and diagnostic prefetch count should be configurable."""
    minimal = Settings(
        _env_file=None,
        database_url="sqlite+aiosqlite:///:memory:",
        api_host="127.0.0.1",
        api_port=8000,
        cors_origins=["http://localhost:3000"],
        llm_provider="gemini",
        gemini_api_key="test-key",
        gemini_model="gemini-4-hydrogen",
        jwt_secret_key="test-secret",
    )
    assert minimal.llm_timeout_seconds == 35.0
    assert minimal.diagnostic_prefetch_count == 2
    assert minimal.max_answer_draft_chars == 10000
    assert minimal.gemini_diagnostic_thinking_budget == 0
    assert minimal.gemini_extraction_temperature == 0.0
    assert minimal.study_pack_concurrency == 3
    assert minimal.max_graph_extract_chars == 60000
    assert minimal.graph_extract_timeout_retries == 1
    assert minimal.graph_extract_retry_backoff_seconds == 2.0
    assert minimal.max_questions_per_concept_safety_cap == 25
    assert minimal.short_answer_keyword_pass_ratio == 0.6
    assert minimal.long_answer_keyword_pass_ratio == 0.55
    assert minimal.applied_keyword_pass_ratio == 0.55
    assert minimal.default_enabled_question_types == [
        "mcq",
        "short_answer",
        "long_answer",
        "applied",
    ]
    assert minimal.jwt_algorithm == "HS256"
    assert minimal.jwt_expire_minutes == 1440
    assert minimal.google_client_id is None
    assert test_settings.diagnostic_prefetch_count == 2


def test_google_client_id_blank_normalizes_to_none() -> None:
    """Blank GOOGLE_CLIENT_ID should normalize to None."""
    blank = make_test_settings(google_client_id="   ")
    assert blank.google_client_id is None
    configured = make_test_settings(google_client_id="  12345.apps.googleusercontent.com  ")
    assert configured.google_client_id == "12345.apps.googleusercontent.com"


def test_jwt_secret_key_required_and_non_blank() -> None:
    """JWT_SECRET_KEY must be provided and cannot be empty/whitespace."""
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            database_url="sqlite+aiosqlite:///:memory:",
            api_host="127.0.0.1",
            api_port=8000,
            cors_origins=["http://localhost:3000"],
            llm_provider="gemini",
            gemini_api_key="test-key",
            gemini_model="gemini-4-hydrogen",
            jwt_secret_key="   ",
        )
