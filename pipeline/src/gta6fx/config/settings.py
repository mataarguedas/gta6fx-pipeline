"""Environment-driven settings (CLAUDE.md §7). Secrets are SecretStr so they never print."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from gta6fx.ingest.http import DEFAULT_REPO_URL

#: Matches infra/docker-compose.yml. Local development only.
LOCAL_DATABASE_URL = "postgresql+psycopg://gta6fx:gta6fx@localhost:5432/gta6fx"


def normalize_database_url(url: str) -> str:
    """Force the psycopg 3 driver for bare ``postgres://`` / ``postgresql://`` DSNs."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix) :]
    return url


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
    )

    database_url: str = LOCAL_DATABASE_URL
    socrata_app_token: SecretStr | None = None
    fbi_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    openai_model: str | None = None
    openai_monthly_budget_usd: float = Field(default=0.50, ge=0)
    publish_dir: Path | None = None
    raw_dir: Path = Path("raw")  # raw Parquet archive, e.g. /srv/raw on the VPS (PRD §4.4)
    revalidate_url: str | None = None
    revalidate_secret: SecretStr | None = None
    healthcheck_url: str | None = None
    repo_url: str = DEFAULT_REPO_URL  # User-Agent contact URL (PRD §9 Politeness)

    @field_validator("database_url", mode="before")
    @classmethod
    def _normalize_url(cls, value: object) -> object:
        if isinstance(value, str):
            return normalize_database_url(value.strip() or LOCAL_DATABASE_URL)
        return value

    @field_validator(
        "openai_model", "revalidate_url", "healthcheck_url", "publish_dir", mode="before"
    )
    @classmethod
    def _empty_is_none(cls, value: object) -> object:
        # .env.example ships every key with an empty value.
        return None if value == "" else value

    @field_validator("raw_dir", mode="before")
    @classmethod
    def _default_raw_dir(cls, value: object) -> object:
        return Path("raw") if value in ("", None) else value

    @field_validator("repo_url", mode="before")
    @classmethod
    def _default_repo_url(cls, value: object) -> object:
        return DEFAULT_REPO_URL if value in ("", None) else value

    @field_validator(
        "socrata_app_token", "fbi_api_key", "openai_api_key", "revalidate_secret", mode="before"
    )
    @classmethod
    def _empty_secret_is_none(cls, value: object) -> object:
        return None if value == "" else value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
