"""Dashboard stats: read what ``sleepstats`` already computed for one baby and window.

This service never defines a sleep number itself. The summary comes from
``sleepstats.store.window_summaries`` (which calls ``summarize()``), and the daily rows
from ``sleep_daily_stats`` via ``load_daily``, so the dashboards, the chatbot and the
definitions in docs/SLEEP_METRICS.md can't drift apart.

For the main-screen card (#32) it adds two things:

* ``centers``: the mean *and* the median of the card's numbers, from
  ``sleepstats.windows.centers()`` over the same window's rows.
* ``today``: the current sleep day's row so far and the wake window running now.

For the week comparison (#34), ``compare`` hands the last 30 days' rows to
``sleepstats.compare.compare_week``, which works out every change and its direction.
"""

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from baby_sleep.models import Baby
from baby_sleep.schemas import (
    MeanMedian,
    StatsCentersOut,
    StatsCompareOut,
    StatsDayOut,
    StatsDays,
    StatsOut,
    StatsSummaryOut,
    StatsTodayOut,
)
from baby_sleep.services.sleep import get_last_finished, get_open_session
from baby_sleep.sleepstats.compare import MONTH, compare_week
from baby_sleep.sleepstats.daily import sleep_day_of
from baby_sleep.sleepstats.store import find_last_night, load_daily, window_summaries
from baby_sleep.sleepstats.windows import WindowCenters, centers


def build_centers(c: WindowCenters) -> StatsCentersOut:
    """Map ``sleepstats``' window centers to the API shape (no numbers computed here)."""
    return StatsCentersOut(
        bedtime=MeanMedian(mean=c.bedtime_mean, median=c.bedtime_median),
        wake_time=MeanMedian(mean=c.wake_mean, median=c.wake_median),
        night_sleep_min=MeanMedian(mean=c.night_sleep_mean_min, median=c.night_sleep_median_min),
        night_wakings=MeanMedian(mean=c.wakings_mean, median=c.wakings_median),
        longest_stretch_min=MeanMedian(
            mean=c.longest_stretch_mean_min, median=c.longest_stretch_median_min
        ),
        naps_count=MeanMedian(mean=c.naps_mean, median=c.naps_median),
        nap_min_total=MeanMedian(mean=c.nap_total_mean_min, median=c.nap_total_median_min),
        total_sleep_min=MeanMedian(mean=c.total_sleep_mean_min, median=c.total_sleep_median_min),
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
            centers=build_centers(centers(rows)),
            daily=[StatsDayOut.model_validate(r.model_dump()) for r in rows],
            today=today,
        )

    def compare(self, baby: Baby, now: datetime) -> StatsCompareOut:
        """This week vs the previous week and vs the last 30 days, as of ``now`` (UTC).

        The weeks end with the same last completed night as every other window
        (``find_last_night``, which ``window_summaries`` uses too), so "this week" here
        is the 7-day summary's window. The 30 days are loaded once.
        """
        end = find_last_night(self.db, baby, now)
        if end is None:
            return StatsCompareOut(week=None)
        rows = load_daily(self.db, baby.id, end - timedelta(days=MONTH - 1), end)
        return StatsCompareOut(week=compare_week(rows, end))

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
        wake_window_min = (
            max(0, round((now - awake_since).total_seconds() / 60)) if awake_since else None
        )
        return StatsTodayOut(
            date=today,
            day=StatsDayOut.model_validate(row.model_dump()) if row else None,
            night_pending=pending,
            awake_since=awake_since,
            current_wake_window_min=wake_window_min,
        )
