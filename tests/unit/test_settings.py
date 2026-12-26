"""Settings that protect secrets and paid calls."""

from pricepilot.config import Settings


def test_blank_api_key_means_no_key(monkeypatch) -> None:
    # Docker Compose passes unset variables as empty strings.
    monkeypatch.setenv("PRICEPILOT_API_KEY", "")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    monkeypatch.setenv("PRICEPILOT_DATABASE_URL", "")
    settings = Settings(_env_file=None)
    assert settings.api_key is None
    assert settings.anthropic_api_key is None
    assert settings.database_url is None


def test_secrets_are_masked(monkeypatch) -> None:
    monkeypatch.setenv("PRICEPILOT_API_KEY", "very-secret")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "also-secret")
    shown = repr(Settings(_env_file=None))
    assert "very-secret" not in shown
    assert "also-secret" not in shown


def test_paid_calls_are_off_by_default(monkeypatch) -> None:
    monkeypatch.delenv("PRICEPILOT_AI_ENABLED", raising=False)
    assert Settings(_env_file=None).ai_enabled is False
