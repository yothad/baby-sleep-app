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

The limits are the providers' published free-tier numbers. They change from time to
time: each constant in ``tuning.py`` says where it comes from and when it was read; update
it there.
"""

import enum
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from baby_sleep.config import Settings
from baby_sleep.models import ChatTrace, LLMCall

# The limits: the providers' free-tier numbers and the "near" share live in tuning.py, each
# with where it comes from and when it was read (#152). Imported under the same names, so
# ``from baby_sleep.services.usage import NEAR_LIMIT_SHARE`` keeps working.
from baby_sleep.tuning import (
    DATABASE_LIMIT_BYTES,
    GEMINI_REQUESTS_PER_DAY,
    GEMINI_TOKENS_PER_DAY,
    GITHUB_ACTIONS_MINUTES_PER_MONTH,
    GROQ_REQUESTS_PER_DAY,
    GROQ_TOKENS_PER_DAY,
    NEAR_LIMIT_SHARE,
    RENDER_FREE_HOURS_PER_MONTH,
    SUPABASE_EGRESS_GB_PER_MONTH,
)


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


@dataclass(frozen=True)
class ModelUse:
    """One model's LLM use in a period: answers that used it, and their tokens."""

    model: str
    calls: int
    input_tokens: int
    output_tokens: int

    @property
    def tokens(self) -> int:
        return self.input_tokens + self.output_tokens


def llm_use_by_model(db: Session, since: datetime, until: datetime) -> list[ModelUse]:
    """LLM calls and tokens per model, from ``since`` up to but not including ``until``.

    The one place that says what an LLM call is: a row of ``llm_calls`` **with a model**
    (rows without one are FAQ, cache and data answers, which called no LLM). Shared by
    this report and by the daily collector of the project dashboards (#382), so the two
    can't count differently. It reads four columns only (``created_at``, ``model``,
    ``input_tokens``, ``output_tokens``) and returns totals per model, never a row: the
    collector runs it on production with a login that may read nothing else.
    """
    rows = db.execute(
        select(
            LLMCall.model,
            func.count(LLMCall.model),
            func.coalesce(func.sum(LLMCall.input_tokens), 0),
            func.coalesce(func.sum(LLMCall.output_tokens), 0),
        )
        .where(
            LLMCall.model.is_not(None),  # no model = no LLM call (FAQ, cache, data)
            LLMCall.created_at >= since,
            LLMCall.created_at < until,
        )
        .group_by(LLMCall.model)
        .order_by(LLMCall.model)
    ).all()
    return [ModelUse(str(model), int(calls), int(i), int(o)) for model, calls, i, o in rows]


# RATE_LIMIT_ERROR as Postgres writes it (the same pattern; ``regexp_matches`` returns the
# provider name of each refusal). tests/test_usage.py compares the two on the same texts.
RATE_LIMIT_ERROR_SQL = text(
    "SELECT t.created_at, lower(m.found[1]), count(*)"
    " FROM chat_traces AS t,"
    " regexp_matches(t.error, :pattern, 'g') AS m (found)"
    " WHERE t.error LIKE '%(429)%' AND t.created_at >= :since AND t.created_at < :until"
    " GROUP BY t.created_at, lower(m.found[1])"
    " ORDER BY t.created_at"
)


def rate_limit_errors(
    db: Session, since: datetime, until: datetime
) -> list[tuple[datetime, Counter[str]]]:
    """The 429 refusals in ``chat_traces.error`` from ``since`` up to, not including, ``until``.

    One entry per moment a trace with at least one was written: that time and the
    refusals per provider. Shared with the collector (#382), which runs it on **staging
    only**: the table holds parents' chat text, and the production login gets no right
    on it.

    On Postgres the text is matched **in the database** and only the provider's name and
    a count come back, so an error text (which may quote a provider's answer) never
    leaves the database (#382, security review). On SQLite, which has no such function,
    the few texts are read and matched here with the same pattern (``rate_limits_in``).
    """
    found: dict[datetime, Counter[str]] = {}
    if db.get_bind().dialect.name == "postgresql":
        rows = db.execute(
            RATE_LIMIT_ERROR_SQL,
            {"pattern": RATE_LIMIT_ERROR.pattern, "since": since, "until": until},
        ).all()
        for created_at, provider, refusals in rows:
            found.setdefault(created_at.astimezone(UTC), Counter())[provider] += int(refusals)
        return sorted(found.items())
    texts = db.execute(
        select(ChatTrace.created_at, ChatTrace.error)
        .where(
            ChatTrace.error.contains("(429)"),
            ChatTrace.created_at >= since,
            ChatTrace.created_at < until,
        )
        .order_by(ChatTrace.created_at)
    ).all()
    for created_at, error in texts:
        counts = rate_limits_in(error or "")
        if counts:
            found.setdefault(created_at, Counter()).update(counts)
    return sorted(found.items())


def postgres_database_size(db: Session) -> int:
    """The size of the connected Postgres database in bytes (what Supabase counts)."""
    return int(db.scalar(text("SELECT pg_database_size(current_database())")) or 0)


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
            return UsageLine(
                "Database",
                "size (Postgres)",
                postgres_database_size(self.db),
                DATABASE_LIMIT_BYTES,
                "bytes",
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
        # "Up to now", the row written this very microsecond included.
        until = now + timedelta(microseconds=1)

        # provider → [calls today, tokens today, calls month, tokens month,
        #             429s today, 429s month]
        totals: dict[str, list[int]] = {p: [0] * 6 for p in self._configured_providers()}
        for first_index, since in ((0, day_start), (2, month_start)):
            for use in llm_use_by_model(self.db, since, until):
                t = totals.setdefault(provider_for(use.model, self.settings), [0] * 6)
                t[first_index] += use.calls
                t[first_index + 1] += use.tokens

        for created_at, counts in rate_limit_errors(self.db, month_start, until):
            for provider, n in counts.items():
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
