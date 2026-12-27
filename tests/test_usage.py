"""Free-tier usage report (#43): ``services/usage.py`` and ``baby-sleep usage``.

Synthetic ``llm_calls`` and ``chat_traces`` rows only; no network. "Today" and "this month"
are UTC.
"""

import hashlib
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest
from sqlalchemy.orm import Session, sessionmaker
from typer.testing import Result

from baby_sleep.chat.llm import NamedProvider, complete
from baby_sleep.config import Settings
from baby_sleep.llm.provider import LLMError, Message, OpenAICompatibleProvider
from baby_sleep.llm.redact import Redactor
from baby_sleep.models import Baby, ChatTrace, LLMCall
from baby_sleep.services.usage import (
    Status,
    UsageLine,
    UsageReport,
    UsageService,
    provider_for,
    rate_limit_errors,
    rate_limits_in,
)
from baby_sleep.tuning import (
    DATABASE_LIMIT_BYTES,
    GEMINI_REQUESTS_PER_DAY,
    GROQ_REQUESTS_PER_DAY,
    GROQ_TOKENS_PER_DAY,
    NEAR_LIMIT_SHARE,
)

RunCli = Callable[..., Result]

# Configured like render.yaml: Groq main model, Gemini fallback.
SETTINGS = Settings(
    llm_model_small="openai/gpt-oss-120b",
    llm_provider_name="groq",
    llm_fallback_model="gemini-flash-test",
    llm_fallback_name="gemini",
)
# A shell with no LLM_* settings at all (e.g. only DATABASE_URL set): the case QA found
# in round 1, where Groq's calls fell into "Other".
NO_LLM_SETTINGS = Settings(
    llm_base_url="",
    llm_model_small="",
    llm_model_large="",
    llm_fallback_base_url="",
    llm_fallback_model="",
)
NOW = datetime(2026, 12, 7, 15, 0, tzinfo=UTC)


def _call(db: Session, at: datetime, model: str | None, tokens_in: int, tokens_out: int) -> None:
    db.add(
        LLMCall(
            created_at=at,
            step="chat" if model else "faq",
            language="en",
            model=model,
            input_tokens=tokens_in,
            output_tokens=tokens_out,
        )
    )


def _trace(db: Session, at: datetime, error: str | None) -> None:
    """A synthetic chat trace with only the fields the report reads (plus required ones)."""
    baby = Baby(name="Test Baby")
    db.add(baby)
    db.flush()
    db.add(
        ChatTrace(
            created_at=at, baby_id=baby.id, question="q", kind="fallback", answer="a", error=error
        )
    )


# The error text as chat/llm.py and llm/provider.py write it to chat_traces.error.
GROQ_429 = 'groq: LLM request failed (429): {"error":{"message":"Rate limit reached"}}'
GEMINI_429 = "gemini: LLM request failed (429): quota exceeded"
GROQ_500 = "groq: LLM request failed (500): server error"


def _line(report: UsageReport, service: str, what: str) -> UsageLine:
    return next(x for x in report.lines if x.service == service and x.what == what)


def _report(
    factory: sessionmaker[Session], now: datetime = NOW, settings: Settings = SETTINGS
) -> UsageReport:
    with factory() as db:
        return UsageService(db, settings).report(now)


# ---------- status rule ----------


@pytest.mark.parametrize(
    ("used", "limit", "status"),
    [
        (0, 100, Status.OK),
        (79, 100, Status.OK),
        (80, 100, Status.NEAR),  # NEAR_LIMIT_SHARE = 80%
        (99, 100, Status.NEAR),
        (100, 100, Status.OVER),
        (5, None, Status.NO_LIMIT),
    ],
)
def test_status_from_share_of_limit(used: int, limit: int | None, status: Status) -> None:
    assert NEAR_LIMIT_SHARE == 0.8
    line = UsageLine("Groq", "calls today", used, limit, "")
    assert line.status is status


@pytest.mark.parametrize(
    ("used", "limit", "shown", "status"),
    [
        (159_000, 200_000, "79%", Status.OK),  # 79.5% would round UP to 80% next to "OK"
        (799, 1_000, "79%", Status.OK),
        (800, 1_000, "80%", Status.NEAR),
        (249, 250, "99%", Status.NEAR),  # not "100% near limit"
        (250, 250, "100%", Status.OVER),
        (29, 100, "29%", Status.OK),  # 0.29 * 100 is 28.999… in floats
    ],
)
def test_percentage_is_rounded_down_so_it_agrees_with_the_status(
    used: int, limit: int, shown: str, status: Status
) -> None:
    line = UsageLine("Groq", "tokens today", used, limit, "tokens")
    report = UsageReport("2026-12-07", "2026-12", [line])
    row = report.as_table().splitlines()[2]
    assert row.endswith(f"{shown}  {status.value}"), row
    assert line.status is status


def test_provider_comes_from_settings_then_the_model_name() -> None:
    assert provider_for("openai/gpt-oss-120b", SETTINGS) == "groq"
    assert provider_for("gemini-flash-test", SETTINGS) == "gemini"
    # A model that is no longer configured (old rows) still lands on its provider by name.
    assert provider_for("Gemini-old-model", SETTINGS) == "gemini"
    assert provider_for("llama-3.1-8b-instant", SETTINGS) == "groq"
    assert provider_for("qwen/qwen3-32b", SETTINGS) == "groq"
    assert provider_for("some-unknown-model", SETTINGS) == "other"


def test_without_llm_settings_known_models_still_count_against_their_provider() -> None:
    assert provider_for("openai/gpt-oss-120b", NO_LLM_SETTINGS) == "groq"
    assert provider_for("gemini-flash-test", NO_LLM_SETTINGS) == "gemini"
    assert provider_for("some-unknown-model", NO_LLM_SETTINGS) == "other"


# ---------- LLM calls and tokens ----------


def test_llm_calls_and_tokens_per_provider_today_and_this_month(
    db_session_factory: sessionmaker[Session],
) -> None:
    with db_session_factory() as db:
        today = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)
        earlier = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)
        _call(db, today, "openai/gpt-oss-120b", 1000, 200)
        _call(db, today, "openai/gpt-oss-120b", 500, 100)
        _call(db, earlier, "openai/gpt-oss-120b", 3000, 0)
        _call(db, today, "gemini-flash-test", 40, 10)
        _call(db, today, None, 0, 0)  # FAQ answer: no LLM call, not counted
        db.commit()
    r = _report(db_session_factory)

    assert _line(r, "Groq", "calls today").used == 2
    assert _line(r, "Groq", "calls today").limit == GROQ_REQUESTS_PER_DAY
    assert _line(r, "Groq", "tokens today").used == 1800
    assert _line(r, "Groq", "tokens today").limit == GROQ_TOKENS_PER_DAY
    assert _line(r, "Groq", "calls this month").used == 3
    assert _line(r, "Groq", "calls this month").status is Status.NO_LIMIT
    assert _line(r, "Groq", "tokens this month").used == 4800
    assert _line(r, "Gemini", "calls today").used == 1
    assert _line(r, "Gemini", "calls today").limit == GEMINI_REQUESTS_PER_DAY
    assert _line(r, "Gemini", "tokens this month").used == 50


def test_near_limit_when_todays_calls_pass_80_percent(
    db_session_factory: sessionmaker[Session],
) -> None:
    near = int(GROQ_REQUESTS_PER_DAY * NEAR_LIMIT_SHARE)
    with db_session_factory() as db:
        for i in range(near):
            _call(db, datetime(2026, 12, 7, 0, i % 60, tzinfo=UTC), "openai/gpt-oss-120b", 10, 0)
        db.commit()
    r = _report(db_session_factory)
    assert _line(r, "Groq", "calls today").status is Status.NEAR
    assert _line(r, "Groq", "tokens today").status is Status.OK
    assert r.near_or_over == [_line(r, "Groq", "calls today")]


def test_today_and_month_boundaries_are_utc(
    db_session_factory: sessionmaker[Session],
) -> None:
    """At 00:30 UTC on 1 December, a call at 23:59 UTC on 30 November belongs to
    neither "today" nor "this month" (in Israel it was already 1 December, 01:59)."""
    with db_session_factory() as db:
        _call(db, datetime(2026, 11, 30, 23, 59, tzinfo=UTC), "openai/gpt-oss-120b", 100, 0)
        _call(db, datetime(2026, 12, 1, 0, 0, tzinfo=UTC), "openai/gpt-oss-120b", 7, 0)
        db.commit()
    r = _report(db_session_factory, now=datetime(2026, 12, 1, 0, 30, tzinfo=UTC))
    assert _line(r, "Groq", "calls today").used == 1
    assert _line(r, "Groq", "tokens this month").used == 7
    assert (r.today, r.month) == ("2026-12-01", "2026-12")


def test_no_llm_calls_still_shows_the_configured_providers(
    db_session_factory: sessionmaker[Session],
) -> None:
    r = _report(db_session_factory)
    assert _line(r, "Groq", "calls today").used == 0
    assert _line(r, "Gemini", "calls today").used == 0
    assert all(x.status in (Status.OK, Status.NO_LIMIT) for x in r.lines)


def test_without_llm_settings_groq_near_limit_is_still_reported(
    db_session_factory: sessionmaker[Session],
) -> None:
    """QA round 1: with no LLM_* settings, 801 Groq calls showed as "Groq 0, OK"."""
    with db_session_factory() as db:
        for i in range(801):
            _call(db, datetime(2026, 12, 7, 1, i % 60, tzinfo=UTC), "openai/gpt-oss-120b", 200, 50)
        db.commit()
    r = _report(db_session_factory, settings=NO_LLM_SETTINGS)
    calls = _line(r, "Groq", "calls today")
    assert (calls.used, calls.status) == (801, Status.NEAR)
    assert _line(r, "Groq", "tokens today").status is Status.OVER  # 200,250 of 200,000
    assert _line(r, "Gemini", "calls today").used == 0  # both free tiers still listed
    assert not any(x.service == "Other" for x in r.lines)
    assert r.unknown_model_calls == 0
    assert "WARNING" not in r.as_table()


def test_calls_from_an_unknown_model_get_a_warning_line(
    db_session_factory: sessionmaker[Session],
) -> None:
    with db_session_factory() as db:
        _call(db, datetime(2026, 12, 7, 9, 0, tzinfo=UTC), "some-unknown-model", 10, 5)
        _call(db, datetime(2026, 12, 3, 9, 0, tzinfo=UTC), "some-unknown-model", 10, 5)
        db.commit()
    r = _report(db_session_factory, settings=NO_LLM_SETTINGS)
    assert _line(r, "Other", "calls this month").used == 2
    assert _line(r, "Other", "calls today").limit is None
    assert r.unknown_model_calls == 2
    table = r.as_table()
    assert "WARNING: 2 LLM call(s) this month" in table
    assert "counted against no limit" in table


def test_now_in_another_timezone_is_converted_to_utc(
    db_session_factory: sessionmaker[Session],
) -> None:
    """1 Dec 01:30 in Israel is 30 Nov 23:30 UTC: "today" is 30 Nov and the month November."""
    with db_session_factory() as db:
        _call(db, datetime(2026, 11, 30, 22, 0, tzinfo=UTC), "openai/gpt-oss-120b", 5, 0)
        _call(db, datetime(2026, 11, 30, 21, 0, tzinfo=UTC), "openai/gpt-oss-120b", 5, 0)
        db.commit()
    israel = datetime(2026, 12, 1, 1, 30, tzinfo=ZoneInfo("Asia/Jerusalem"))
    r = _report(db_session_factory, now=israel)
    assert (r.today, r.month) == ("2026-11-30", "2026-11")
    assert _line(r, "Groq", "calls today").used == 2
    assert _line(r, "Groq", "calls this month").used == 2


# ---------- rate-limit (429) errors, from chat_traces.error (#147) ----------


def test_rate_limits_are_read_from_the_error_text() -> None:
    assert rate_limits_in(GROQ_429) == {"groq": 1}  # Groq refused, Gemini answered
    assert rate_limits_in(f"{GROQ_429}; {GEMINI_429}") == {"groq": 1, "gemini": 1}  # both
    assert rate_limits_in(f"{GROQ_429} retry: {GROQ_429}; {GEMINI_429}") == {
        "groq": 2,  # the first request and the numbers-check retry
        "gemini": 1,
    }
    assert rate_limits_in(GROQ_500) == {}  # other errors aren't rate limits
    assert rate_limits_in("Groq: LLM request failed (429): x") == {"groq": 1}  # any case
    assert rate_limits_in("") == {}
    # A retry with no earlier error: pipeline.py writes " retry: …" after the empty error,
    # so the text starts with a space, then "retry: ".
    assert rate_limits_in(f" retry: {GROQ_429}") == {"groq": 1}


def test_provider_names_with_spaces_or_slashes_are_kept_whole() -> None:
    """LLM_PROVIDER_NAME is free text: "Groq Cloud" must not become "Cloud" (QA, #185)."""
    error = (
        "Groq Cloud: LLM request failed (429): x; google/gemini: LLM request failed (429): y"
        " retry: Groq Cloud: LLM request failed (429): z"
    )
    assert rate_limits_in(error) == {"groq cloud": 2, "google/gemini": 1}


def test_a_two_word_provider_name_lands_on_its_configured_lines(
    db_session_factory: sessionmaker[Session],
) -> None:
    settings = SETTINGS.model_copy(update={"llm_provider_name": "Groq Cloud"})
    with db_session_factory() as db:
        _trace(
            db, datetime(2026, 12, 7, 9, 0, tzinfo=UTC), "Groq Cloud: LLM request failed (429): x"
        )
        db.commit()
    r = _report(db_session_factory, settings=settings)
    assert _line(r, "Groq cloud", "rate-limited (429) today").used == 1
    assert not any(x.service == "Cloud" for x in r.lines)


# ---- the error text as the real chatbot code writes it (chat/llm.py, llm/provider.py) ----
# If Track B ever changes that text, these tests fail instead of the report quietly
# showing 0 rate limits. They import the chatbot modules only; nothing there is changed.


# A 429 message as Groq writes it (synthetic numbers). Its "; " is what pins the ";" left
# out of the provider name in RATE_LIMIT_ERROR (review of #185): without it, the text from
# "Requested ..." up to the next provider's ": LLM request failed (429)" (no ":" in between)
# would be read as one provider name.
GROQ_RATE_LIMIT_MESSAGE = (
    "Rate limit reached for model `synthetic-model` in organization `org_synthetic` service"
    " tier `on_demand` on tokens per minute (TPM); Requested 1200, please try again in 2s"
)


def _provider_answering(status: int) -> OpenAICompatibleProvider:
    """A real OpenAICompatibleProvider whose HTTP calls get ``status`` from a fake server."""
    body = (
        {"choices": [{"message": {"content": "An answer."}}], "usage": {}}
        if status == 200
        else {"error": {"message": GROQ_RATE_LIMIT_MESSAGE}}
    )
    p = OpenAICompatibleProvider("https://llm.example/v1", "test-key")
    p._client = httpx.Client(
        base_url="https://llm.example/v1",
        transport=httpx.MockTransport(lambda _req: httpx.Response(status, json=body)),
    )
    return p


HI = [Message(role="user", content="hi")]


def test_the_chatbot_error_text_when_every_provider_is_rate_limited() -> None:
    """pipeline.py stores str(LLMError) when every provider failed."""
    chain = [
        NamedProvider("groq", _provider_answering(429), "m"),
        NamedProvider("gemini", _provider_answering(429), "m"),
    ]
    with pytest.raises(LLMError) as e:
        complete(chain, HI, 10, redactor=Redactor())
    assert rate_limits_in(str(e.value)) == {"groq": 1, "gemini": 1}


def test_the_chatbot_error_text_when_the_fallback_answered() -> None:
    """pipeline.py stores "; ".join(errors) when a later provider answered."""
    chain = [
        NamedProvider("Groq Cloud", _provider_answering(429), "m"),
        NamedProvider("gemini", _provider_answering(200), "m"),
    ]
    result, used, errors = complete(chain, HI, 10, redactor=Redactor())
    assert used.name == "gemini" and result.text == "An answer."
    assert rate_limits_in("; ".join(errors)) == {"groq cloud": 1}


def test_other_chatbot_errors_are_not_rate_limits() -> None:
    chain = [NamedProvider("groq", _provider_answering(500), "m")]
    with pytest.raises(LLMError) as e:
        complete(chain, HI, 10, redactor=Redactor())
    assert rate_limits_in(str(e.value)) == {}


def test_rate_limit_errors_per_provider_today_and_this_month(
    db_session_factory: sessionmaker[Session],
) -> None:
    with db_session_factory() as db:
        today = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)
        _trace(db, today, GROQ_429)
        _trace(db, today, f"{GROQ_429}; {GEMINI_429}")
        _trace(db, today, f"{GROQ_429} retry: {GROQ_429}")  # two refusals in one trace
        _trace(db, today, GROQ_500)  # not a 429
        _trace(db, today, None)  # no error
        _trace(db, datetime(2026, 12, 2, 9, 0, tzinfo=UTC), GROQ_429)  # this month
        _trace(db, datetime(2026, 11, 30, 23, 59, tzinfo=UTC), GROQ_429)  # last month
        db.commit()
    r = _report(db_session_factory)

    assert _line(r, "Groq", "rate-limited (429) today").used == 4
    assert _line(r, "Groq", "rate-limited (429) this month").used == 5
    assert _line(r, "Gemini", "rate-limited (429) today").used == 1
    assert _line(r, "Gemini", "rate-limited (429) this month").used == 1
    # Shown for information: a count of refusals has no limit of its own.
    assert _line(r, "Groq", "rate-limited (429) today").status is Status.NO_LIMIT
    # They don't change the call counts, which come from llm_calls only.
    assert _line(r, "Groq", "calls today").used == 0


def test_rate_limit_day_and_month_bounds_are_utc(
    db_session_factory: sessionmaker[Session],
) -> None:
    """Same bounds as the calls: from 00:00 UTC (included) up to ``now`` (included)."""
    with db_session_factory() as db:
        _trace(db, datetime(2026, 12, 7, 0, 0, tzinfo=UTC), GROQ_429)  # exactly midnight: today
        _trace(db, datetime(2026, 12, 6, 23, 59, 59, tzinfo=UTC), GROQ_429)  # month only
        _trace(db, datetime(2026, 12, 1, 0, 0, tzinfo=UTC), GROQ_429)  # 1st, 00:00: month
        _trace(db, datetime(2026, 11, 30, 23, 59, 59, tzinfo=UTC), GROQ_429)  # last month
        _trace(db, datetime(2026, 12, 7, 15, 0, 1, tzinfo=UTC), GROQ_429)  # after NOW
        db.commit()
    r = _report(db_session_factory)  # NOW = 2026-12-07 15:00 UTC
    assert _line(r, "Groq", "rate-limited (429) today").used == 1
    assert _line(r, "Groq", "rate-limited (429) this month").used == 3


# Texts as the chatbot writes them, and shapes that must not be counted (or not twice).
ERROR_TEXTS = [
    GROQ_429,
    f"{GROQ_429}; {GEMINI_429}",
    f"{GROQ_500}; retry: {GROQ_429}",
    f"{GROQ_429}; retry: {GROQ_429}; {GEMINI_429}",
    "Groq Cloud: LLM request failed (429): slow down",
    "openai/compatible: LLM request failed (429): x",
    GROQ_500,
    "the body quoted (429) but nothing was refused",
    'groq: LLM request failed (429): {"q": "a; b: LLM request failed (429)"}',
    "note: groq: LLM request failed (429): x",
    "first line\ngroq: LLM request failed (429): x",
    "; : LLM request failed (429): no provider name",
    "GROQ: LLM request failed (429): x; groq: LLM request failed (429): y",
]


@pytest.mark.parametrize("error", ERROR_TEXTS)
def test_postgres_counts_rate_limits_as_the_python_pattern_does(
    db_session_factory: sessionmaker[Session], error: str
) -> None:
    """On Postgres the error text is matched in the database, so the text never leaves it
    (#382). The pattern is the same; this checks the two engines read it the same way. On
    SQLite both sides are the Python pattern, so the test passes trivially there."""
    with db_session_factory() as db:
        _trace(db, NOW, error)
        db.commit()
        found = rate_limit_errors(db, NOW - timedelta(hours=1), NOW + timedelta(hours=1))
    expected = rate_limits_in(error)
    assert found == ([(NOW, expected)] if expected else [])


def test_no_rate_limit_errors_shows_zero(db_session_factory: sessionmaker[Session]) -> None:
    r = _report(db_session_factory)
    assert _line(r, "Groq", "rate-limited (429) today").used == 0
    assert _line(r, "Gemini", "rate-limited (429) this month").used == 0


# ---------- database size ----------


def test_database_size(db_session_factory: sessionmaker[Session]) -> None:
    r = _report(db_session_factory)
    line = next(x for x in r.lines if x.service == "Database")
    assert line.limit == DATABASE_LIMIT_BYTES
    with db_session_factory() as db:
        bind = db.get_bind()
        if bind.dialect.name == "sqlite":
            assert line.what == "size (local SQLite file)"
            assert line.used == Path(str(bind.engine.url.database)).stat().st_size
        else:
            assert line.what == "size (Postgres)"
            assert line.used > 0


# ---------- the command ----------


def test_usage_command_prints_the_table_and_the_dashboard_reminder(
    run_cli: RunCli,
    db_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from baby_sleep import cli

    monkeypatch.setattr(cli, "get_settings", lambda: SETTINGS)
    with db_session_factory() as db:
        _call(db, datetime.now(UTC), "openai/gpt-oss-120b", 123, 4)
        _trace(db, datetime.now(UTC), GROQ_429)
        db.commit()
    r = run_cli("usage")
    assert r.exit_code == 0, r.output
    out = r.output
    assert "UTC" in out
    assert "Database" in out and "Groq" in out and "Gemini" in out
    assert "calls today" in out and "OK" in out
    assert "rate-limited (429) today" in out
    assert "Render" in out and "GitHub Actions" in out  # the reminder line
    assert "Supabase egress" in out


def test_usage_command_writes_nothing(
    run_cli: RunCli,
    db_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Read-only: same rows before and after, and on SQLite the same file bytes."""
    from sqlalchemy import func, select

    from baby_sleep import cli

    monkeypatch.setattr(cli, "get_settings", lambda: NO_LLM_SETTINGS)
    with db_session_factory() as db:
        _call(db, datetime.now(UTC), "openai/gpt-oss-120b", 1, 1)
        db.commit()

    def snapshot() -> tuple[int, str]:
        with db_session_factory() as db:
            rows = db.scalar(select(func.count()).select_from(LLMCall)) or 0
            bind = db.get_bind()
            digest = ""
            if bind.dialect.name == "sqlite":
                digest = hashlib.sha256(
                    Path(str(bind.engine.url.database)).read_bytes()
                ).hexdigest()
        return rows, digest

    before = snapshot()
    r = run_cli("usage")
    assert r.exit_code == 0, r.output
    assert snapshot() == before
