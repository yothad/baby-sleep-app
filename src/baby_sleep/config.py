"""App settings, read from environment variables / .env (validated by Pydantic)."""

from functools import lru_cache
from typing import Literal, Self

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # "prod" turns off the /docs pages and refuses to start with unsafe settings.
    environment: Literal["dev", "prod"] = "dev"

    database_url: str = "sqlite:///./data/baby_sleep.db"

    # Public address of the app; used to build links in emails.
    app_base_url: str = "http://localhost:8000"

    # ---- Supabase Auth (identity) ----
    # Project URL, e.g. https://abcd1234.supabase.co
    supabase_url: str = ""
    # Publishable ("anon") key. Public by design: the phone app needs it to talk to Supabase Auth.
    supabase_publishable_key: str = ""
    # Only for projects that still sign tokens with the legacy shared secret (HS256).
    # New projects use asymmetric keys, verified via the project's public JWKS; leave empty.
    supabase_jwt_secret: SecretStr = SecretStr("")

    # ---- Email (invitations) via SMTP. Empty host = don't send, just log the link. ----
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: SecretStr = SecretStr("")
    email_from: str = ""  # defaults to smtp_username
    email_from_name: str = "Baby Sleep Log"

    # ---- Limits ----
    max_parents_per_baby: int = Field(default=2, ge=1)
    max_consultants_per_baby: int = Field(default=1, ge=0)
    invitation_days: int = Field(default=14, ge=1, le=90)
    invites_per_hour: int = Field(default=10, ge=1)  # per user, against email spam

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

    @field_validator("supabase_url", "app_base_url")
    @classmethod
    def _strip_slash(cls, v: str) -> str:
        return v.strip().rstrip("/")

    @model_validator(mode="after")
    def _safe_in_prod(self) -> Self:
        if self.environment == "prod":
            if self.database_url.startswith("sqlite"):
                raise ValueError("DATABASE_URL must point to Postgres in prod")
            if not self.supabase_url.startswith("https://"):
                raise ValueError("SUPABASE_URL must be set (https://<ref>.supabase.co) in prod")
            if not self.supabase_publishable_key:
                raise ValueError("SUPABASE_PUBLISHABLE_KEY must be set in prod")
            if not self.app_base_url.startswith("https://"):
                raise ValueError("APP_BASE_URL must be the app's https:// address in prod")
        return self

    @property
    def is_prod(self) -> bool:
        return self.environment == "prod"

    @property
    def email_enabled(self) -> bool:
        return bool(self.smtp_host)


@lru_cache
def get_settings() -> Settings:
    return Settings()
