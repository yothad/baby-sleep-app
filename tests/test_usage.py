"""Free-tier usage report (#43): ``services/usage.py`` and ``baby-sleep usage``.

Synthetic ``llm_calls`` rows only; no network. "Today" and "this month" are UTC.
"""

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy.orm import Session, sessionmaker
from typer.testing import Result

from baby_sleep.config import Settings
from baby_sleep.models import LLMCall
from baby_sleep.services.usage import (
    DATABASE_LIMIT_BYTES,
    GEMINI_REQUESTS_PER_DAY,
    GROQ_REQUESTS_PER_DAY,
    GROQ_TOKENS_PER_DAY,
    NEAR_LIMIT_SHARE,
    Status,
    UsageLine,
    UsageReport,
    UsageService,
    provider_for,
)

RunCli = Callable[..., Result]

# Configured like render.yaml: Groq main model, Gemini fallback.
SETTINGS = Settings(
    llm_model_small="openai/gpt-oss-120b",
    llm_provider_name="groq",
    llm_fallback_model="gemini-flash-test",
    llm_fallback_name="gemini",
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


def _line(report: UsageReport, service: str, what: str) -> UsageLine:
    return next(x for x in report.lines if x.service == service and x.what == what)


def _report(factory: sessionmaker[Session], now: datetime = NOW) -> UsageReport:
    with factory() as db:
        return UsageService(db, SETTINGS).report(now)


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


def test_provider_comes_from_settings_then_the_model_name() -> None:
    assert provider_for("openai/gpt-oss-120b", SETTINGS) == "groq"
    assert provider_for("gemini-flash-test", SETTINGS) == "gemini"
    # A model that is no longer configured (old rows) still lands somewhere sensible.
    assert provider_for("gemini-old-model", SETTINGS) == "gemini"
    assert provider_for("some-other-model", SETTINGS) == "other"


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


# ---------- database size ----------


def test_database_size(db_session_factory: sessionmaker[Session]) -> None:
    r = _report(db_session_factory)
    line = next(x for x in r.lines if x.service == "Database")
    assert line.limit == DATABASE_LIMIT_BYTES
    with db_session_factory() as db:
        bind = db.get_bind()
        if bind.dialect.name == "sqlite":
            assert line.what == "size (local SQLite file)"
            assert line.used == Path(str(bind.url.database)).stat().st_size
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
        db.commit()
    r = run_cli("usage")
    assert r.exit_code == 0, r.output
    out = r.output
    assert "UTC" in out
    assert "Database" in out and "Groq" in out and "Gemini" in out
    assert "calls today" in out and "OK" in out
    assert "Render" in out and "GitHub Actions" in out  # the reminder line
