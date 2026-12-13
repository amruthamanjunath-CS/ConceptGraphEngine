"""Tests for Pydantic BaseSettings configuration and BKT workspace settings."""

from pydantic import ValidationError
import pytest

from app.core.config import Settings
from app.schemas.workspace import WorkspaceBKTSettings, WorkspaceBKTSettingsOverride
from tests.conftest import make_test_settings


def test_cors_origins_parses_comma_separated_and_json() -> None:
    """CORS_ORIGINS should accept both comma-separated strings and JSON arrays."""
    csv_settings = make_test_settings(cors_origins="http://localhost:3000, https://app.example.com")
    assert csv_settings.cors_origins == ["http://localhost:3000", "https://app.example.com"]

    json_settings = make_test_settings(cors_origins='["http://localhost:3000"]')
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
