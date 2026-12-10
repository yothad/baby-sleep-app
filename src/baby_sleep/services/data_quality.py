"""Data-quality hints for the dashboards (#36): "some days look incomplete".

Gentle hints, never errors, about two things that spoil the numbers:

1. **A sleep probably missing**: a sleep day whose longest wake window is implausibly long
   for the baby's age. The wake windows are ``sleepstats``' own (``wake_windows_min`` of the
   ``sleep_daily_stats`` row, docs/SLEEP_METRICS.md), and "too long" is the check of
   "Did you forget to log a sleep?" (``prompts.awake_too_long``, #30), with the baby's age
   on that day. Night wakings don't count: they aren't wake windows.
2. **An end time that is a guess**: a sleep the automatic stop ended at its limit (#29,
   ``end_reason = auto_limit``) that no parent has confirmed or corrected yet
   (``reviewed_at`` empty; editing the end makes it ``manual``). An open sleep already past
   its limit is included, shown as the parents will see it once the stop is saved
   (``auto_stop.shown_as_auto_stopped``). Nothing is saved: this is a read, and a
   consultant may make it too.

No rule is defined here: the sleep days, night/nap, wake windows, age limits and the
automatic stop all come from ``sleepstats``, ``prompts`` and ``auto_stop``.
"""

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from baby_sleep.models import Baby, EndReason, SleepSession
from baby_sleep.schemas import HintAutoStopped, HintLongAwake, StatsDays, StatsHintsOut
from baby_sleep.services.auto_stop import age_in_months, shown_as_auto_stopped
from baby_sleep.services.prompts import awake_too_long, forgot_sleep_limit
from baby_sleep.services.sleep import get_open_session, sleep_labels
from baby_sleep.sleepstats.daily import sleep_day_of
from baby_sleep.sleepstats.store import find_last_night, load_daily


def _minutes(a: datetime, b: datetime) -> int:
    return max(0, round((b - a).total_seconds() / 60))


class DataQualityService:
    """Finds the data-quality hints for one baby's log."""

    def __init__(self, db: Session, baby: Baby) -> None:
        self.db = db
        self.baby = baby
        self.tz = ZoneInfo(baby.timezone)

    def hints(self, days: StatsDays, now: datetime) -> StatsHintsOut:
        """The hints for the ``days``-day stats window as of ``now`` (UTC), plus the days
        after it up to today, so a problem from this morning shows at once."""
        first, last = self.span(days, now)
        return StatsHintsOut(
            days=days,
            first=first,
            last=last,
            long_awake=self.long_awake(first, last),
            auto_stopped=self.auto_stopped(first, last, now),
        )

    def span(self, days: StatsDays, now: datetime) -> tuple[date, date]:
        """The sleep days covered: the stats window's ``days`` days, which end with the last
        completed night (``find_last_night``, as ``GET /stats``), or with today when there
        is none yet; through today (the sleep day of ``now``)."""
        today = sleep_day_of(now.astimezone(self.tz))
        end = find_last_night(self.db, self.baby, now) or today
        return end - timedelta(days=days - 1), today

    def long_awake(self, first: date, last: date) -> list[HintLongAwake]:
        """Sleep days in [first, last] whose longest wake window fails ``awake_too_long``
        for the baby's age on that day."""
        out: list[HintLongAwake] = []
        for row in load_daily(self.db, self.baby.id, first, last):
            if not row.wake_windows_min:
                continue
            longest = max(row.wake_windows_min)
            # The age on the day itself (noon local), as the prompt uses the age at the time.
            noon = datetime.combine(row.date, time(12), tzinfo=self.tz).astimezone(UTC)
            months = age_in_months(self.baby, noon)
            if awake_too_long(timedelta(minutes=longest), months):
                limit = round(forgot_sleep_limit(months).total_seconds() / 60)
                out.append(
                    HintLongAwake(date=row.date, longest_awake_min=longest, usual_max_min=limit)
                )
        return out

    def auto_stopped(self, first: date, last: date, now: datetime) -> list[HintAutoStopped]:
        """Unconfirmed automatic stops whose sleep day is in [first, last], and the open
        sleep if it is past its limit, oldest first."""
        # Midnight before ``first``: no sleep of sleep day ``first`` starts earlier (its
        # earliest is an early-morning nap from 04:00); older ones are dropped by label.
        since = datetime.combine(first, time(0), tzinfo=self.tz).astimezone(UTC)
        # Every sleep from ``since`` on, not only the stops: a label depends on the sleeps
        # around it (an early-morning nap needs the night before it, rule 4a; a late catnap
        # the sleep after it, rule 3; SLEEP_METRICS §2), and ``sleep_labels`` only adds
        # context before the oldest and after the newest row it is given (review of #212).
        rows = list(
            self.db.scalars(
                select(SleepSession)
                .where(SleepSession.baby_id == self.baby.id, SleepSession.start_at >= since)
                .order_by(SleepSession.start_at)
            )
        )
        # The open sleep as the parents will see it once its stop is saved (nothing saved).
        running = get_open_session(self.db, self.baby.id)
        if running is not None:
            rows = shown_as_auto_stopped(self.db, self.baby, rows, now)
        labels = sleep_labels(self.db, self.baby, rows, now=now)
        out: list[HintAutoStopped] = []
        for s in rows:
            label = labels[s.id]
            if (
                s.end_reason != EndReason.AUTO_LIMIT
                or s.reviewed_at is not None
                or s.end_at is None
                or not first <= label.sleep_day <= last
            ):
                continue
            out.append(
                HintAutoStopped(
                    sleep_id=s.id,
                    date=label.sleep_day,
                    night=label.night,
                    start_at=s.start_at,
                    end_at=s.end_at,
                    minutes=_minutes(s.start_at, s.end_at),
                    running=running is not None and s.id == running.id,
                )
            )
        return out
