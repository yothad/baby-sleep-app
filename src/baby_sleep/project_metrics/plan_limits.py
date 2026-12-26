"""Plan limits: how much of the Claude plan's weekly and 5-hour limits is used (#497).

Defined in plain words in ``docs/PROJECT_METRICS.md`` ("Plan limits"). Claude Code logs the
two percentages while it works; ``scripts/period_usage.py`` puts them in the usage record of
the period, or, when no tokens could be counted, in a comment of their own. The records are
public, so they hold as little as the dashboard needs: the last weekly percentage with its
hour and the date of the reset, and the highest 5-hour percentage without any time.
"""

from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated, Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

from baby_sleep import tuning
from baby_sleep.project_metrics.agent_tokens import (
    ISRAEL,
    MAX_PERIOD,
    RECORDS_ISSUE,
    RecordTime,
    counted_comments,
    record_json,
    utc_day,
)
from baby_sleep.project_metrics.github import GitHubClient

# The comments that hold readings: the period records, and the readings alone (MARKER and
# LIMITS_MARKER of the script).
LIMITS_MARKERS = ("<!-- period-usage v1 -->", "<!-- plan-limits v1 -->")
MAX_USED_PCT = 150.0  # the script writes 150 for anything above it
HOUR = timedelta(hours=1)
# The latest date a week can reset, from the day of its record: 7 days after a reading that
# was taken at most 36 hours after the day began.
MAX_RESET_DAYS = 11

UsedPct = Annotated[float, Field(ge=0, le=MAX_USED_PCT, allow_inf_nan=False, strict=True)]


class _Part(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


class WeeklyReading(_Part):
    """The last reading of the weekly limit in a record."""

    weekly_used_pct: UsedPct
    weekly_read_hour: AwareDatetime
    weekly_resets_on: date


class FiveHourReading(_Part):
    """The highest reading of the 5-hour limit in a record."""

    five_hour_max_pct: UsedPct


class LimitsRecord(_Part):
    """A comment that may hold readings. ``limits`` is looked at part by part."""

    kind: Literal["period_usage", "plan_limits"]
    since: RecordTime
    until: RecordTime
    limits: Any = None

    @property
    def day(self) -> date:
        """The day its readings count on: the same as its tokens."""
        return self.since.astimezone(ISRAEL).date()


class PlanLimitsRow(BaseModel):
    """One row of ``metrics.plan_limits``: one day's readings.

    The times are numbers counted from ``day``: ``metrics`` holds no other time or date.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    day: date
    weekly_used_pct: float | None = None
    weekly_read_hour: int | None = None  # hours from 00:00 UTC of ``day``
    weekly_reset_days: int | None = None  # days from ``day`` to the date of the reset
    five_hour_max_pct: float | None = None


def _part[Part: _Part](model: type[Part], limits: Any) -> Part | None:
    try:
        return model.model_validate(limits)
    except (ValidationError, RecursionError):
        return None


def limits_row(record: LimitsRecord) -> PlanLimitsRow | None:
    """The row of one record; None when it holds no reading that makes sense."""
    values: dict[str, Any] = {}
    weekly = _part(WeeklyReading, record.limits)
    if (
        weekly
        and record.since - HOUR <= weekly.weekly_read_hour <= record.until
        and 0 <= (reset_days := (weekly.weekly_resets_on - record.day).days) <= MAX_RESET_DAYS
    ):
        midnight = datetime.combine(record.day, time.min, tzinfo=UTC)
        values = {
            "weekly_used_pct": round(weekly.weekly_used_pct, 1),
            "weekly_read_hour": (weekly.weekly_read_hour - midnight) // HOUR,
            "weekly_reset_days": reset_days,
        }
    if five_hour := _part(FiveHourReading, record.limits):
        values["five_hour_max_pct"] = round(five_hour.five_hour_max_pct, 1)
    return PlanLimitsRow(day=record.day, **values) if values else None


class PlanLimitsSource:
    """The collector's source for ``metrics.plan_limits``: the usage records on GitHub."""

    name = "plan limits"
    table = "plan_limits"
    row_model = PlanLimitsRow
    # As for the agent tokens: it reads the same comments, and a record may come late.
    recompute_days = tuning.AGENT_TOKENS_RECOMPUTE_DAYS

    def __init__(self, github: GitHubClient, issues: Sequence[int] = (RECORDS_ISSUE,)) -> None:
        self.github = github
        self.issues = issues

    def rows(self, first_day: date, last_day: date) -> list[PlanLimitsRow]:
        """One row per day with a reading, from ``first_day`` to ``last_day`` (today): of two
        records of one day, the one that ends last, or was posted last."""
        records = []
        for body in counted_comments(self.github, self.issues, first_day):
            record = _part(LimitsRecord, record_json(body, LIMITS_MARKERS))
            if (
                record
                and timedelta(0) < record.until - record.since <= MAX_PERIOD
                and utc_day(record.until) <= last_day
            ):
                records.append(record)
        rows = {}
        for record in sorted(records, key=lambda r: r.until):
            if (row := limits_row(record)) and first_day <= row.day <= last_day:
                rows[row.day] = row
        return [rows[day] for day in sorted(rows)]
