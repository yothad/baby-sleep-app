"""Dashboard stats: read what ``sleepstats`` already computed for one baby and window.

This service never defines a sleep number itself. The summary comes from
``sleepstats.store.window_summaries`` (which calls ``summarize()``), and the daily rows
from ``sleep_daily_stats`` via ``load_daily``, so the dashboards, the chatbot and the
definitions in docs/SLEEP_METRICS.md can't drift apart.

For the main-screen card (#32) it adds two things:

* ``centers``: the mean *and* the median of the card's numbers. ``summarize()`` gives one
  of the two per number; the other is taken over the same complete-day rows with
  ``sleepstats``' own helpers (same rounding, same clock-time circles).
* ``today``: the current sleep day's row so far and the wake window running now.
"""

import statistics
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from baby_sleep.models import Baby
from baby_sleep.schemas import (
    MeanMedian,
    StatsCentersOut,
    StatsDayOut,
    StatsDays,
    StatsOut,
    StatsSummaryOut,
    StatsTodayOut,
)
from baby_sleep.services.sleep import get_last_finished, get_open_session
from baby_sleep.sleepstats.daily import DailyStats, sleep_day_of
from baby_sleep.sleepstats.store import load_daily, window_summaries

# The clock-time circles and rounding helpers summarize() uses (SLEEP_METRICS §7), so a
# mean here is rounded exactly like summarize()'s means. They're module-private in
# sleepstats; a follow-up can move "both mean and median" into summarize() itself once
# the night-window change (#10) has landed.
from baby_sleep.sleepstats.windows import (
    BEDTIME_CUT,
    MORNING_CUT,
    WindowSummary,
    _from_min,
    _mean,
    _median,
    _to_min,
)


def _mean_time(times: list[time], cut: time) -> time | None:
    """Mean clock time on the circle cut at ``cut`` (23:50 and 00:10 give 00:00)."""
    if not times:
        return None
    return _from_min(statistics.mean(_to_min(t, cut) for t in times), cut)


def _one_decimal(values: list[int], how: str) -> float | None:
    """Mean or median with one decimal, like summarize()'s wakings and naps per day."""
    if not values:
        return None
    fn = statistics.mean if how == "mean" else statistics.median
    return round(fn(values), 1)


def build_centers(summary: WindowSummary, rows: list[DailyStats]) -> StatsCentersOut:
    """Mean and median of the card's numbers over the complete days in ``rows``.

    ``rows`` are the window's daily rows; ``summary`` is ``summarize()`` for the same
    window, whose value is used wherever it already has the mean or the median.
    """
    done = [r for r in rows if r.complete]

    def ints(attr: str) -> list[int]:
        return [v for r in done if (v := getattr(r, attr)) is not None]

    def times(attr: str) -> list[time]:
        return [v for r in done if (v := getattr(r, attr)) is not None]

    naps = [r.naps_count for r in done]
    nap_total = [r.nap_min_total for r in done]
    return StatsCentersOut(
        bedtime=MeanMedian(
            mean=_mean_time(times("bedtime"), BEDTIME_CUT), median=summary.bedtime_median
        ),
        wake_time=MeanMedian(
            mean=_mean_time(times("wake_time"), MORNING_CUT), median=summary.wake_median
        ),
        night_sleep_min=MeanMedian(
            mean=summary.night_sleep_mean_min, median=_median(ints("night_sleep_min"))
        ),
        night_wakings=MeanMedian(
            mean=summary.wakings_mean, median=_one_decimal(ints("night_wakings"), "median")
        ),
        longest_stretch_min=MeanMedian(
            mean=_mean(ints("longest_stretch_min")), median=summary.longest_stretch_median_min
        ),
        naps_count=MeanMedian(mean=summary.naps_mean, median=_one_decimal(naps, "median")),
        nap_min_total=MeanMedian(mean=summary.nap_total_mean_min, median=_median(nap_total)),
    )


class StatsService:
    """Builds the stats responses for the dashboards (#31 and the slices after it)."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def window(self, baby: Baby, days: StatsDays, now: datetime) -> StatsOut:
        """Summary plus daily rows for the ``days`` sleep days ending with the last
        completed night (as of ``now``, UTC), and the current sleep day so far.
        Summary empty until there is a completed night."""
        # All the standard windows at once, exactly as the chatbot asks for them, so both
        # always see the same numbers for the same window.
        summary = next((w for w in window_summaries(self.db, baby, now) if w.days == days), None)
        last_night = summary.end if summary else None
        today = self.today(baby, now, last_night)
        if summary is None:
            return StatsOut(days=days, summary=None, centers=None, daily=[], today=today)
        rows = load_daily(self.db, baby.id, summary.start, summary.end)
        return StatsOut(
            days=days,
            summary=StatsSummaryOut.model_validate(summary.model_dump()),
            centers=build_centers(summary, rows),
            daily=[StatsDayOut.model_validate(r.model_dump()) for r in rows],
            today=today,
        )

    def today(self, baby: Baby, now: datetime, last_night: date | None) -> StatsTodayOut:
        """The current sleep day so far (as of ``now``, UTC).

        ``last_night`` is the window's last completed night (None if there is none).
        """
        tz = ZoneInfo(baby.timezone)
        today = sleep_day_of(now.astimezone(tz))
        # A few days back is enough: an older night would be over by now.
        recent = load_daily(self.db, baby.id, today - timedelta(days=2), today)
        row = next((r for r in recent if r.date == today), None)

        # Every row's night that is newer than the last *completed* one isn't over yet
        # (SLEEP_METRICS §6); the rows themselves don't depend on the clock.
        newest_night = max((r.date for r in recent if r.wake_at is not None), default=None)
        pending = newest_night is not None and (last_night is None or newest_night > last_night)

        awake_since: datetime | None = None
        if row is not None and not pending and get_open_session(self.db, baby.id) is None:
            last = get_last_finished(self.db, baby.id)
            awake_since = last.end_at if last else None
        window = max(0, round((now - awake_since).total_seconds() / 60)) if awake_since else None
        return StatsTodayOut(
            date=today,
            day=StatsDayOut.model_validate(row.model_dump()) if row else None,
            night_pending=pending,
            awake_since=awake_since,
            current_wake_window_min=window,
        )
