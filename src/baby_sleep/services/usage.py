"""Free-tier usage report (#43, DEVELOPMENT.md rule 8): how close each free tier is to its limit.

Read-only: it reads the app's own database (its size, the ``llm_calls`` table and the
``error`` column of ``chat_traces``) and makes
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
Requests that failed (e.g. a 429 rate-limit error) still count against Groq's daily limit
but leave no trace in ``llm_calls``: an answer that fell back to Gemini is logged with the
Gemini model only, and an answer where every provider failed has no model at all. So the
Groq numbers here are a lower bound.

Rate-limit errors (#147, docs/CHATBOT_NOTES.md §4): the "rate-limited (429)" lines count the
HTTP 429 refusals written to ``chat_traces.error`` (``rate_limits_in``), per provider, today
and this month. They are shown next to the calls, not added to them: whether a refused
request counts against a daily quota differs per provider, and many 429s come from the
per-minute limits. They are a lower bound too: the error text is cut at 2,000 characters,
and a numbers-check retry that hit a 429 but was then answered by the fallback leaves no
error behind (the chatbot keeps only the retry's failure, not its fallback errors).

Provider: ``llm_calls`` stores the model name only. The configured models decide which
provider served it (``provider_for``); without LLM settings, known model names do
(``MODEL_NAME_PROVIDERS``). Calls from an unknown model show as "Other", which has no
limit to compare with, and the table prints a warning line about them.

The limits below are the providers' published free-tier numbers. They change from time to
time: each constant says where it comes from and when it was read; update it there.
"""

import enum
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import case, func, select, text
from sqlalchemy.orm import Session

from baby_sleep.config import Settings
from baby_sleep.models import ChatTrace, LLMCall

# ---- Limits (read December 2026; check the linked pages when a number looks off) ----

# Supabase free plan: 500 MB database per project.
# https://supabase.com/pricing  (also docs/LLM_LEARNING_PLAN.md, "Supabase free tier limits")
# The page doesn't say whether "MB" means 1,000,000 or 1,048,576 bytes. We use the smaller
# (decimal MB, 500,000,000 bytes), so the warning comes early rather than late; the table
# shows MB in the same decimal unit.
DATABASE_LIMIT_BYTES = 500 * 1000 * 1000

# Groq free plan, model openai/gpt-oss-120b (the model in render.yaml): 1,000 requests and
# 200,000 tokens per day (and 30 requests / 8,000 tokens per minute, see
# docs/CHATBOT_NOTES.md §4; per-minute limits aren't checked here).
# https://console.groq.com/docs/rate-limits  (limits differ per model)
GROQ_REQUESTS_PER_DAY = 1_000
GROQ_TOKENS_PER_DAY = 200_000

# Gemini API free tier, Flash models: about 250 requests per day; no daily token limit
# (only per minute). https://ai.google.dev/gemini-api/docs/rate-limits  (differs per model)
# UNCERTAIN: Google has cut its free daily quotas more than once, and the limit depends on
# the exact model in LLM_FALLBACK_MODEL. Check the rate-limits page above (or the AI Studio
# usage page) for that model and lower this number if it's smaller.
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

# Known model names → provider, used when a model isn't in the LLM settings (e.g. a shell
# with only DATABASE_URL, or rows from a model that's no longer configured). A model whose
# name contains the text on the left counts against that provider. Groq's free models are
# open-weight ones (https://console.groq.com/docs/models).
MODEL_NAME_PROVIDERS: dict[str, str] = {
    "gemini": "gemini",
    "gpt-oss": "groq",
    "llama": "groq",
    "qwen": "groq",
}

OTHER_PROVIDER = "other"

# One refused request in chat_traces.error, as chat/llm.py and llm/provider.py write it:
# "<provider name>: LLM request failed (429): <response body>". Several are joined by "; "
# (and "retry: " for the numbers-check retry), so one error can hold several. The name is
# free text (LLM_PROVIDER_NAME, e.g. "Groq Cloud"), so it is read whole from where the
# chatbot puts it: the start of the text, or right after "; " or "retry: ".
# tests/test_usage.py builds this text with the real chatbot code
# (test_the_chatbot_error_text_*), so a change there makes a test fail instead of this
# report quietly showing 0. A provider name holding ":" or ";" can never match, so its
# 429s would show as 0: names like "Groq" or "Gemini" are fine.
RATE_LIMIT_ERROR = re.compile(r"(?:^|; |retry: )([^;:]+?): LLM request failed \(429\)")

DASHBOARD_REMINDER = (
    f"Not readable here, check the dashboards: Render free hours "
    f"({RENDER_FREE_HOURS_PER_MONTH} h/month, both services share them) at "
    f"dashboard.render.com > Billing; GitHub Actions minutes "
    f"({GITHUB_ACTIONS_MINUTES_PER_MONTH:,} min/month) at github.com/settings/billing; "
    f"Supabase egress ({SUPABASE_EGRESS_GB_PER_MONTH} GB/month) at the project's Usage page."
)

UNKNOWN_MODEL_WARNING = (
    "WARNING: {calls:,} LLM call(s) this month came from a model this report doesn't know "
    '(the "Other" lines), so they are counted against no limit. Set LLM_MODEL_SMALL / '
    "LLM_FALLBACK_MODEL as on the server, or add the model to MODEL_NAME_PROVIDERS in "
    "services/usage.py."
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
    def percent(self) -> int | None:
        """The share as a whole percentage, rounded DOWN so it agrees with the status:
        79.5% shows as 79% (OK) and 249/250 as 99% (near limit), never 80% OK or 100% near.
        Integer arithmetic avoids float surprises (e.g. 0.29 * 100 = 28.999…)."""
        return self.used * 100 // self.limit if self.limit else None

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
        """Lines at or above NEAR_LIMIT_SHARE of their limit: the ones to act on.

        The table marks them "near limit" / "OVER limit"; this list is for code (and the
        tests) that need only those lines. The agent cycle doesn't read it: it runs the
        command on a local database only (agent-cycle step 7, PR #139)."""
        return [x for x in self.lines if x.status in (Status.NEAR, Status.OVER)]

    @property
    def unknown_model_calls(self) -> int:
        """Calls this month from models no provider was found for (the "Other" lines)."""
        return sum(
            x.used
            for x in self.lines
            if x.service == OTHER_PROVIDER.capitalize() and x.what == "calls this month"
        )

    def as_table(self) -> str:
        """A short fixed-width text table, plus the dashboard reminder."""
        header = ("Service", "What", "Used", "Limit", "Use", "Status")
        rows = [header] + [
            (
                x.service,
                x.what,
                _fmt(x.used, x.unit),
                _fmt(x.limit, x.unit) if x.limit else "-",
                f"{x.percent}%" if x.percent is not None else "-",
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
        warning = ""
        if self.unknown_model_calls:
            warning = "\n\n" + UNKNOWN_MODEL_WARNING.format(calls=self.unknown_model_calls)
        return f"{title}\n{body}{warning}\n\n{DASHBOARD_REMINDER}"


def _fmt(n: int, unit: str) -> str:
    """Bytes as decimal MB (like DATABASE_LIMIT_BYTES) with one decimal; counts with
    thousands separators."""
    return f"{n / 1_000_000:.1f} MB" if unit == "bytes" else f"{n:,}"


def provider_for(model: str, settings: Settings) -> str:
    """Which provider served ``model``: ``llm_calls`` stores only the model name.

    The configured models decide first (LLM_MODEL_SMALL / LARGE → LLM_PROVIDER_NAME,
    LLM_FALLBACK_MODEL → LLM_FALLBACK_NAME). Otherwise a known name decides
    (MODEL_NAME_PROVIDERS: "gpt-oss…" → groq, "gemini…" → gemini), else "other".
    """
    if model in (settings.llm_model_small, settings.llm_model_large):
        return settings.llm_provider_name.lower()
    if settings.llm_fallback_model and model == settings.llm_fallback_model:
        return settings.llm_fallback_name.lower()
    name = model.lower()
    return next((p for part, p in MODEL_NAME_PROVIDERS.items() if part in name), OTHER_PROVIDER)


def rate_limits_in(error: str) -> Counter[str]:
    """Rate-limit (HTTP 429) refusals in one ``chat_traces.error`` text: provider → count.

    The provider is the name the chatbot used (LLM_PROVIDER_NAME / LLM_FALLBACK_NAME),
    lower-cased like the rest of the report.
    """
    return Counter(name.lower() for name in RATE_LIMIT_ERROR.findall(error))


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
        """Calls, tokens and rate-limit errors per provider, today and this month (UTC)."""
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

        # provider → [calls today, tokens today, calls month, tokens month,
        #             429s today, 429s month]
        totals: dict[str, list[int]] = {p: [0] * 6 for p in self._configured_providers()}
        for model, calls_m, tokens_m, calls_d, tokens_d in rows:
            t = totals.setdefault(provider_for(model, self.settings), [0] * 6)
            for i, n in enumerate((calls_d, tokens_d, calls_m, tokens_m)):
                t[i] += int(n)

        # Rate-limit errors: few rows, so the text is matched here rather than in SQL.
        errors = self.db.execute(
            select(ChatTrace.created_at, ChatTrace.error).where(
                ChatTrace.error.contains("(429)"),
                ChatTrace.created_at >= month_start,
                ChatTrace.created_at <= now,
            )
        ).all()
        for created_at, error in errors:
            for provider, n in rate_limits_in(error or "").items():
                t = totals.setdefault(provider, [0] * 6)
                t[5] += n
                if created_at >= day_start:
                    t[4] += n

        lines: list[UsageLine] = []
        for provider, (calls_d, tokens_d, calls_m, tokens_m, limit_d, limit_m) in totals.items():
            # A provider without limits here shows "-" and no warning. Today that is only
            # "Other", which the table's WARNING line covers; a new LLM_PROVIDER_NAME needs its
            # limits added to PROVIDER_LIMITS too, or its use goes unchecked (review on #139).
            limits = PROVIDER_LIMITS.get(provider, DailyLimits(None, None))
            name = provider.capitalize()
            lines += [
                UsageLine(name, "calls today", calls_d, limits.requests, "calls"),
                UsageLine(name, "tokens today", tokens_d, limits.tokens, "tokens"),
                UsageLine(name, "calls this month", calls_m, None, "calls"),
                UsageLine(name, "tokens this month", tokens_m, None, "tokens"),
                UsageLine(name, "rate-limited (429) today", limit_d, None, "calls"),
                UsageLine(name, "rate-limited (429) this month", limit_m, None, "calls"),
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
