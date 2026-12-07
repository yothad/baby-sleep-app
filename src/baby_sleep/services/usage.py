"""Free-tier usage report (#43, DEVELOPMENT.md rule 8): how close each free tier is to its limit.

Read-only: it reads the app's own database (its size and the ``llm_calls`` table) and makes
no network calls, so it needs no new setting and no outside account. What can't be read
that way (Render hours, GitHub Actions minutes, egress) becomes a reminder to check the
dashboards.

Time periods: "today" is the UTC calendar day (00:00 UTC to now) and "this month" the UTC
calendar month. UTC rather than the baby's timezone because these are provider quotas,
not sleep data (the sleep-day rule of SLEEP_METRICS.md §1 doesn't apply), and Groq counts
in UTC. Gemini resets its daily quota at midnight Pacific time, so for Gemini "today" is
an approximation (off by up to 8 hours).

Counting: one ``llm_calls`` row is one chatbot answer that used an LLM (rows without a
model, e.g. FAQ, cache and data answers, made no LLM call and aren't counted). When an
answer failed the numbers check and was retried, its row holds the tokens of both
requests but counts as one call, so "calls" can be slightly below the provider's count.

The limits below are the providers' published free-tier numbers. They change from time to
time: each constant says where it comes from and when it was read; update it there.
"""

import enum
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import case, func, select, text
from sqlalchemy.orm import Session

from baby_sleep.config import Settings
from baby_sleep.models import LLMCall

# ---- Limits (read December 2026; check the linked pages when a number looks off) ----

# Supabase free plan: 500 MB database per project.
# https://supabase.com/pricing  (also docs/LLM_LEARNING_PLAN.md, "Supabase free tier limits")
DATABASE_LIMIT_BYTES = 500 * 1024 * 1024

# Groq free plan, model openai/gpt-oss-120b (the model in render.yaml): 1,000 requests and
# 200,000 tokens per day (and 30 requests / 8,000 tokens per minute, see
# docs/CHATBOT_NOTES.md §4; per-minute limits aren't checked here).
# https://console.groq.com/docs/rate-limits  (limits differ per model)
GROQ_REQUESTS_PER_DAY = 1_000
GROQ_TOKENS_PER_DAY = 200_000

# Gemini API free tier, Flash models: about 250 requests per day; no daily token limit
# (only per minute). https://ai.google.dev/gemini-api/docs/rate-limits  (differs per model)
GEMINI_REQUESTS_PER_DAY = 250
GEMINI_TOKENS_PER_DAY: int | None = None

# Not readable here without an API token, so only shown in the reminder line:
# Render free plan: 750 free instance hours per month per workspace (production and
# staging share them; a sleeping service uses none). https://render.com/docs/free
RENDER_FREE_HOURS_PER_MONTH = 750
# GitHub Free, private repository: 2,000 Actions minutes per month.
# https://docs.github.com/en/billing/managing-billing-for-github-actions/about-billing-for-github-actions
GITHUB_ACTIONS_MINUTES_PER_MONTH = 2_000
# Supabase free plan: 5 GB egress per month. https://supabase.com/pricing
SUPABASE_EGRESS_GB_PER_MONTH = 5

# Our own choice, not a provider number: warn at 80%, leaving time to decide before a tier
# runs out.
NEAR_LIMIT_SHARE = 0.8


@dataclass(frozen=True)
class DailyLimits:
    """A provider's free daily quota; ``None`` = no daily limit of that kind."""

    requests: int | None
    tokens: int | None


# Provider label (as in LLM_PROVIDER_NAME / LLM_FALLBACK_NAME) → its free daily limits.
PROVIDER_LIMITS: dict[str, DailyLimits] = {
    "groq": DailyLimits(GROQ_REQUESTS_PER_DAY, GROQ_TOKENS_PER_DAY),
    "gemini": DailyLimits(GEMINI_REQUESTS_PER_DAY, GEMINI_TOKENS_PER_DAY),
}

DASHBOARD_REMINDER = (
    f"Not readable here, check the dashboards: Render free hours "
    f"({RENDER_FREE_HOURS_PER_MONTH} h/month, both services share them) at "
    f"dashboard.render.com > Billing; GitHub Actions minutes "
    f"({GITHUB_ACTIONS_MINUTES_PER_MONTH:,} min/month) at github.com/settings/billing; "
    f"Supabase egress ({SUPABASE_EGRESS_GB_PER_MONTH} GB/month) at the project's Usage page."
)


class Status(enum.StrEnum):
    """How close a line is to its limit."""

    OK = "OK"
    NEAR = "near limit"
    OVER = "OVER limit"
    NO_LIMIT = "-"  # nothing to compare with (e.g. monthly LLM use: the quotas are daily)


@dataclass(frozen=True)
class UsageLine:
    """One row of the report. ``used`` and ``limit`` share a unit: bytes, calls or tokens."""

    service: str
    what: str
    used: int
    limit: int | None
    unit: str  # "bytes" is shown as MB; anything else as a plain count

    @property
    def share(self) -> float | None:
        """Used / limit (0.85 = 85%), or None without a limit."""
        return self.used / self.limit if self.limit else None

    @property
    def status(self) -> Status:
        share = self.share
        if share is None:
            return Status.NO_LIMIT
        if share >= 1:
            return Status.OVER
        return Status.NEAR if share >= NEAR_LIMIT_SHARE else Status.OK


@dataclass(frozen=True)
class UsageReport:
    """The whole report. ``today`` (YYYY-MM-DD) and ``month`` (YYYY-MM) are UTC."""

    today: str
    month: str
    lines: list[UsageLine] = field(default_factory=list)

    @property
    def near_or_over(self) -> list[UsageLine]:
        """Lines at or above NEAR_LIMIT_SHARE of their limit: what the cycle report flags."""
        return [x for x in self.lines if x.status in (Status.NEAR, Status.OVER)]

    def as_table(self) -> str:
        """A short fixed-width text table, plus the dashboard reminder."""
        header = ("Service", "What", "Used", "Limit", "Use", "Status")
        rows = [header] + [
            (
                x.service,
                x.what,
                _fmt(x.used, x.unit),
                _fmt(x.limit, x.unit) if x.limit else "-",
                f"{x.share:.0%}" if x.share is not None else "-",
                x.status.value,
            )
            for x in self.lines
        ]
        widths = [max(len(r[i]) for r in rows) for i in range(len(header))]
        body = "\n".join(
            "  ".join(cell.ljust(w) for cell, w in zip(r, widths, strict=True)).rstrip()
            for r in rows
        )
        title = f"Free-tier usage (today = {self.today} UTC, since 00:00 UTC; month = {self.month})"
        return f"{title}\n{body}\n\n{DASHBOARD_REMINDER}"


def _fmt(n: int, unit: str) -> str:
    """Bytes as MB with one decimal; counts with thousands separators."""
    return f"{n / 1024 / 1024:.1f} MB" if unit == "bytes" else f"{n:,}"


def provider_for(model: str, settings: Settings) -> str:
    """Which provider served ``model``: ``llm_calls`` stores only the model name.

    The configured models decide first (LLM_MODEL_SMALL / LARGE → LLM_PROVIDER_NAME,
    LLM_FALLBACK_MODEL → LLM_FALLBACK_NAME). Rows from a model that's no longer configured
    fall back to the name ("gemini…" → gemini), else "other".
    """
    if model in (settings.llm_model_small, settings.llm_model_large):
        return settings.llm_provider_name.lower()
    if settings.llm_fallback_model and model == settings.llm_fallback_model:
        return settings.llm_fallback_name.lower()
    return "gemini" if "gemini" in model.lower() else "other"


class UsageService:
    """Builds the usage report from one database session. Read-only."""

    def __init__(self, db: Session, settings: Settings) -> None:
        self.db = db
        self.settings = settings

    def report(self, now: datetime) -> UsageReport:
        """The report at ``now`` (a timezone-aware datetime; converted to UTC)."""
        now = now.astimezone(UTC)
        return UsageReport(
            today=f"{now:%Y-%m-%d}",
            month=f"{now:%Y-%m}",
            lines=[self._database_line(), *self._llm_lines(now)],
        )

    def _database_line(self) -> UsageLine:
        """Database size: ``pg_database_size`` on Postgres (what Supabase counts), the file
        size on SQLite (a local stand-in; 0 for an in-memory database)."""
        bind = self.db.get_bind()
        if bind.dialect.name == "postgresql":
            size = self.db.scalar(text("SELECT pg_database_size(current_database())"))
            return UsageLine(
                "Database", "size (Postgres)", int(size or 0), DATABASE_LIMIT_BYTES, "bytes"
            )
        path = bind.engine.url.database
        size = Path(path).stat().st_size if path and path != ":memory:" else 0
        return UsageLine(
            "Database", "size (local SQLite file)", size, DATABASE_LIMIT_BYTES, "bytes"
        )

    def _llm_lines(self, now: datetime) -> list[UsageLine]:
        """Calls and tokens per provider, today and this month (UTC)."""
        day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        month_start = day_start.replace(day=1)
        is_today = LLMCall.created_at >= day_start
        tokens = LLMCall.input_tokens + LLMCall.output_tokens
        rows = self.db.execute(
            select(
                LLMCall.model,
                func.count(),
                func.coalesce(func.sum(tokens), 0),
                func.coalesce(func.sum(case((is_today, 1), else_=0)), 0),
                func.coalesce(func.sum(case((is_today, tokens), else_=0)), 0),
            )
            .where(
                LLMCall.model.is_not(None),  # no model = no LLM call (FAQ, cache, data)
                LLMCall.created_at >= month_start,
                LLMCall.created_at <= now,
            )
            .group_by(LLMCall.model)
        ).all()

        # provider → [calls today, tokens today, calls month, tokens month]
        totals: dict[str, list[int]] = {p: [0, 0, 0, 0] for p in self._configured_providers()}
        for model, calls_m, tokens_m, calls_d, tokens_d in rows:
            t = totals.setdefault(provider_for(model, self.settings), [0, 0, 0, 0])
            for i, n in enumerate((calls_d, tokens_d, calls_m, tokens_m)):
                t[i] += int(n)

        lines: list[UsageLine] = []
        for provider, (calls_d, tokens_d, calls_m, tokens_m) in totals.items():
            limits = PROVIDER_LIMITS.get(provider, DailyLimits(None, None))
            name = provider.capitalize()
            lines += [
                UsageLine(name, "calls today", calls_d, limits.requests, "calls"),
                UsageLine(name, "tokens today", tokens_d, limits.tokens, "tokens"),
                UsageLine(name, "calls this month", calls_m, None, "calls"),
                UsageLine(name, "tokens this month", tokens_m, None, "tokens"),
            ]
        return lines

    def _configured_providers(self) -> list[str]:
        """Providers to show even with no calls yet: the configured ones, else Groq and
        Gemini (the free tiers in DEVELOPMENT.md rule 8)."""
        s = self.settings
        names = []
        if s.llm_base_url or s.llm_model_small:
            names.append(s.llm_provider_name.lower())
        if s.llm_fallback_base_url or s.llm_fallback_model:
            names.append(s.llm_fallback_name.lower())
        return list(dict.fromkeys(names)) or list(PROVIDER_LIMITS)
