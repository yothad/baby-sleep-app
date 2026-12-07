"""App settings, read from environment variables / .env (validated by Pydantic)."""

from functools import lru_cache
from typing import Literal, Self

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # "prod" turns off the /docs pages and refuses to start with unsafe settings.
    environment: Literal["dev", "prod"] = "dev"

    # Which copy of the app this is. "staging" serves app icons with an orange STAGING band
    # and the name "Sleep Log (staging)", so the staging app is never mistaken for the live one
    # on a phone's home screen. Production and local runs keep the normal icons.
    app_variant: Literal["production", "staging"] = "production"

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
    # Secret ("service role") key. Used by the server only to send invitation emails through
    # Supabase Auth's "Invite user" (#172), and by the admin CLI (test user, demo logins).
    # An environment variable only (Render, your local .env): never in the repo, logs or
    # responses. Empty = invitations go by SMTP, or by copy link.
    supabase_secret_key: SecretStr = SecretStr("")

    # ---- Email (invitations) via SMTP, used only when Supabase invites aren't set up.
    # Render's free plan blocks SMTP ports, so there it never connects (#172).
    # Empty host = don't send, just log the link. ----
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

    # ---- Chatbot LLM: any OpenAI-compatible API (free tier now, paid later) ----
    llm_base_url: str = ""  # e.g. https://api.groq.com/openai/v1 ; empty = chatbot off
    llm_api_key: SecretStr = SecretStr("")
    llm_model_small: str = ""  # default model for RAG answers
    llm_model_large: str = ""  # only for complex turns (plan intake)
    # Prices per million tokens, for cost logging: {"model": [input, output]}
    llm_prices: dict[str, tuple[float, float]] = Field(default_factory=dict)
    # Reasoning models (gpt-oss) spend output tokens on hidden thinking, so leave room.
    llm_max_output_tokens: int = Field(default=1200, ge=50, le=8000)
    # Sent as "reasoning_effort" when set (low|medium|high). Only for reasoning models.
    llm_reasoning_effort: str = ""
    llm_provider_name: str = "groq"  # label stored in traces
    # Optional fallback provider, used when the main one errors (e.g. rate limit 429).
    llm_fallback_base_url: str = ""  # e.g. https://generativelanguage.googleapis.com/v1beta/openai
    llm_fallback_api_key: SecretStr = SecretStr("")
    llm_fallback_model: str = ""  # e.g. gemini-3.6-flash
    llm_fallback_reasoning_effort: str = ""
    llm_fallback_name: str = "gemini"
    chat_messages_per_day: int = Field(default=30, ge=1)  # per user
    # History: last N turns; older answers than the newest `chat_full_answers` are replaced
    # by their one-line summary. A gap of `chat_session_gap_hours` starts a new conversation.
    chat_history_turns: int = Field(default=6, ge=0, le=30)
    chat_full_answers: int = Field(default=4, ge=0, le=30)
    chat_session_gap_hours: float = Field(default=6, gt=0)
    chat_context_budget_tokens: int = Field(default=3000, ge=500)
    # Cost-ladder thresholds (cosine similarity). Placeholders until tuned on the eval set.
    faq_match_threshold: float = Field(default=0.90, ge=0, le=1)
    cache_match_threshold: float = Field(default=0.95, ge=0, le=1)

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
        """SMTP is set up (the fallback way to send invitations)."""
        return bool(self.smtp_host)

    @property
    def supabase_invite_enabled(self) -> bool:
        """Invitations can be emailed through Supabase Auth's "Invite user" (#172)."""
        return self.supabase_url.startswith("https://") and bool(
            self.supabase_secret_key.get_secret_value()
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
