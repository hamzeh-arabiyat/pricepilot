"""Environment-driven settings. Every value can be overridden with a ``PRICEPILOT_*`` variable."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    """Runtime settings.

    Secrets are read from the environment only and are held as ``SecretStr`` so they never
    appear in logs or tracebacks.
    """

    model_config = SettingsConfigDict(
        env_prefix="PRICEPILOT_",
        env_file=PROJECT_ROOT / ".env",
        extra="ignore",
        # A blank variable means "not set". Otherwise a blank API key would count as a key.
        env_ignore_empty=True,
    )

    scale: Literal["demo", "full"] = "demo"
    seed: int = 20241202

    # Storage. With no database URL an embedded PostgreSQL server is started under pgdata_dir.
    database_url: str | None = None
    pgdata_dir: Path = PROJECT_ROOT / ".pgdata"
    data_dir: Path = PROJECT_ROOT / "data"
    artifacts_dir: Path = PROJECT_ROOT / "artifacts"

    # "snapshot" serves the committed read-only extract and needs no database at all.
    store: Literal["postgres", "snapshot"] = "postgres"
    snapshot_dir: Path = PROJECT_ROOT / "assets" / "snapshot"

    # API
    api_key: SecretStr | None = Field(
        default=None, description="Required by write endpoints; writes are disabled when unset."
    )
    log_level: str = "INFO"

    # Claude. Live calls need BOTH a credential and this explicit opt-in.
    ai_enabled: bool = False
    ai_model: str = "claude-opus-5-6"
    ai_effort: Literal["low", "medium", "high"] = "medium"
    ai_timeout_seconds: float = 60.0
    ai_max_retries: int = 3
    ai_max_output_tokens: int = 8000
    ai_max_tool_rounds: int = 5
    ai_daily_budget_usd: float = 1.00
    ai_requests_per_minute: int = 10
    anthropic_api_key: SecretStr | None = Field(default=None, validation_alias="ANTHROPIC_API_KEY")

    @property
    def ground_truth_dir(self) -> Path:
        """Simulator parameters. Only ``pricepilot.simulation`` may read from here."""
        return self.data_dir / "ground_truth"

    @property
    def imports_dir(self) -> Path:
        """Accepted rows of each company data import. Never committed."""
        return self.data_dir / "imports"

    @property
    def models_dir(self) -> Path:
        return self.artifacts_dir / "models"


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide settings instance."""
    return Settings()
