"""Plan limits: how much of the Claude plan's 5-hour and weekly limits is used (#497).

Defined in plain words in ``docs/PROJECT_METRICS.md`` ("Plan limits"). The readings come
with the nightly usage records on the records issue (``agent_tokens.py``): Claude Code logs
them while it works, and ``scripts/night_usage.py`` copies the time, the window, the
percentage and the reset time. So they exist only for times a recorded session was running.

A reading is a fact about the whole plan, not about a session: every valid reading counts,
also one in a record that a later record replaced, and the same reading twice is one.
"""

from collections.abc import Iterable, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Literal, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    NonNegativeFloat,
    NonNegativeInt,
    ValidationError,
    model_validator,
)

from baby_sleep import tuning
from baby_sleep.project_metrics.agent_tokens import (
    FIRST_TIME,
    LAST_TIME,
    RECORDS_ISSUE,
    UsageRecord,
    posted_records,
    utc_day,
)
from baby_sleep.project_metrics.github import GitHubClient

LimitWindow = Literal["five_hour", "seven_day"]
# How long each window lasts. A reading can't reset later than that after it was taken.
WINDOW_LENGTH: dict[LimitWindow, timedelta] = {
    "five_hour": timedelta(hours=5),
    "seven_day": timedelta(days=7),
}
WINDOW_LEEWAY = timedelta(hours=1)
MAX_USED_PCT = 150.0  # above 100 with extra usage; far above it the number means something else
MINUTE = timedelta(minutes=1)


class LimitReading(BaseModel):
    """One reading of a record, as ``night_usage.limit_readings`` writes it."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    at: Annotated[AwareDatetime, Field(ge=FIRST_TIME, le=LAST_TIME)]
    window: LimitWindow
    used_pct: Annotated[float, Field(ge=0, le=MAX_USED_PCT, allow_inf_nan=False)]
    resets_at: AwareDatetime

    @model_validator(mode="after")
    def _resets_within_its_window(self) -> Self:
        if not self.at < self.resets_at <= self.at + WINDOW_LENGTH[self.window] + WINDOW_LEEWAY:
            raise ValueError("the reset is not within the window's length")
        return self


class PlanLimitsRow(BaseModel):
    """One row of ``metrics.plan_limits``: one reading.

    The times are numbers of minutes: ``metrics`` holds no time or date but ``day``.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    day: date
    limit_window: LimitWindow
    read_minute: Annotated[int, Field(ge=0, le=1439)]  # minutes after 00:00 UTC of ``day``
    used_pct: NonNegativeFloat
    minutes_to_reset: NonNegativeInt  # from ``read_minute`` to the window's reset


def readings_of(record: UsageRecord) -> list[LimitReading]:
    """The record's readings; one of another form or an unknown window is skipped."""
    found = []
    for item in record.limits:
        try:
            found.append(LimitReading.model_validate(item))
        except ValidationError:
            continue
    return found


def limit_rows(readings: Iterable[LimitReading]) -> list[PlanLimitsRow]:
    """One row per window and minute, by time: the last reading of a minute is kept."""
    rows: dict[tuple[date, int, LimitWindow], PlanLimitsRow] = {}
    for reading in sorted(readings, key=lambda r: r.at):
        at = reading.at.astimezone(UTC)
        minute = at.replace(second=0, microsecond=0)
        midnight = datetime.combine(utc_day(at), datetime.min.time(), tzinfo=UTC)
        row = PlanLimitsRow(
            day=utc_day(at),
            limit_window=reading.window,
            read_minute=(minute - midnight) // MINUTE,
            used_pct=round(reading.used_pct, 1),
            minutes_to_reset=round((reading.resets_at - minute) / MINUTE),
        )
        rows[(row.day, row.read_minute, row.limit_window)] = row
    return [rows[key] for key in sorted(rows)]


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
        """The readings taken from ``first_day`` to ``last_day``."""
        records = posted_records(self.github, self.issues, first_day)
        rows = limit_rows(reading for record in records for reading in readings_of(record))
        return [r for r in rows if first_day <= r.day <= last_day]
