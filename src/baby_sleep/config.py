"""App settings, read from environment variables / .env (validated by Pydantic)."""

from functools import lru_cache
from typing import Literal, Self

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_DEV_SECRET = "dev-only-insecure-secret-change-me"  # noqa: S105 - placeholder, refused in prod


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # "prod" turns off the /docs pages and refuses to start with unsafe defaults.
    environment: Literal["dev", "prod"] = "dev"

    database_url: str = "sqlite:///./data/baby_sleep.db"

    jwt_secret: SecretStr = SecretStr(_DEV_SECRET)
    jwt_algorithm: str = "HS256"
    access_token_days: int = Field(default=60, ge=1, le=365)
    max_members_per_baby: int = Field(default=3, ge=1)

    # Login throttling: after this many failed logins in the window, block for the window.
    login_max_failures: int = Field(default=5, ge=1)
    login_window_minutes: int = Field(default=15, ge=1)

    # Optional error reporting (https://sentry.io). Empty = off.
    sentry_dsn: str = ""

    @field_validator("database_url")
    @classmethod
    def _use_psycopg_driver(cls, v: str) -> str:
        """Accept the URL exactly as Supabase/Render show it (postgres:// or postgresql://)
        and point SQLAlchemy at the psycopg 3 driver."""
        v = v.strip()
        for prefix in ("postgres://", "postgresql://"):
            if v.startswith(prefix):
                return "postgresql+psycopg://" + v.removeprefix(prefix)
        return v

    @model_validator(mode="after")
    def _safe_in_prod(self) -> Self:
        if self.environment == "prod":
            secret = self.jwt_secret.get_secret_value()
            if secret == _DEV_SECRET or len(secret) < 32:
                raise ValueError("JWT_SECRET must be set to a long random value in prod")
            if self.database_url.startswith("sqlite"):
                raise ValueError("DATABASE_URL must point to Postgres in prod")
        return self

    @property
    def is_prod(self) -> bool:
        return self.environment == "prod"


@lru_cache
def get_settings() -> Settings:
    return Settings()
