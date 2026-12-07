"""Database side of sleep stats: rebuild daily rows after a write, read summaries.

``refresh_for_change`` is called by the sleep service in the same transaction as the
change, so the table never disagrees with the log.
"""

import uuid
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from baby_sleep.models import Baby, SleepDailyStats, SleepSession
from baby_sleep.sleepstats.daily import DailyStats, Interval, compute_daily, sleep_day_of
from baby_sleep.sleepstats.daily import night_settled as _settled
from baby_sleep.sleepstats.rules import LAST_NIGHT_SEARCH_DAYS, RULES, WINDOWS
from baby_sleep.sleepstats.windows import WindowSummary, last_completed_night, summarize_all

_FIELDS = [f for f in DailyStats.model_fields if f != "date"]


def _local_noon(d: date, tz: ZoneInfo) -> datetime:
    return datetime.combine(d, time(12, 0), tzinfo=tz).astimezone(UTC)


def _intervals(db: Session, baby_id: uuid.UUID, lo: datetime, hi: datetime) -> list[Interval]:
    rows = db.scalars(
        select(SleepSession).where(
            SleepSession.baby_id == baby_id,
            SleepSession.end_at.is_not(None),
            SleepSession.start_at < hi,
            SleepSession.end_at > lo,
        )
    )
    return [Interval(r.start_at, r.end_at) for r in rows if r.end_at is not None]


def recompute_days(db: Session, baby: Baby, first: date, last: date) -> int:
    """Rebuild rows for sleep days [first, last]. Doesn't commit. Returns rows written."""
    tz = ZoneInfo(baby.timezone)
    ivs = _intervals(
        db,
        baby.id,
        _local_noon(first - timedelta(days=1), tz),
        _local_noon(last + timedelta(days=2), tz),
    )
    rows = compute_daily(ivs, tz, first, last)
    db.execute(
        delete(SleepDailyStats).where(
            SleepDailyStats.baby_id == baby.id,
            SleepDailyStats.date >= first,
            SleepDailyStats.date <= last,
        )
    )
    for r in rows:
        db.add(SleepDailyStats(baby_id=baby.id, date=r.date, **r.model_dump(include=set(_FIELDS))))
    db.flush()
    return len(rows)


def affected_days(baby: Baby, start: datetime, end: datetime | None) -> tuple[date, date]:
    """Sleep days a sleep can change: its own days, the day before (its night may be the
    previous evening's) and the day after (it is that day's morning wake)."""
    tz = ZoneInfo(baby.timezone)
    a = sleep_day_of(start.astimezone(tz), RULES)
    b = sleep_day_of((end or start).astimezone(tz), RULES)
    return a - timedelta(days=1), b + timedelta(days=1)


def refresh_for_change(db: Session, baby: Baby, *ranges: tuple[datetime, datetime | None]) -> None:
    """Recompute the days touched by one or more (start, end) ranges (e.g. before/after an edit)."""
    spans = [affected_days(baby, s, e) for s, e in ranges]
    recompute_days(db, baby, min(a for a, _ in spans), max(b for _, b in spans))


def recompute_all(db: Session, baby: Baby) -> int:
    first_start = db.scalar(
        select(SleepSession.start_at)
        .where(SleepSession.baby_id == baby.id)
        .order_by(SleepSession.start_at)
        .limit(1)
    )
    if first_start is None:
        db.execute(delete(SleepDailyStats).where(SleepDailyStats.baby_id == baby.id))
        return 0
    first, _ = affected_days(baby, first_start, None)
    last = datetime.now(UTC).astimezone(ZoneInfo(baby.timezone)).date()
    return recompute_days(db, baby, first, last)


def load_daily(db: Session, baby_id: uuid.UUID, first: date, last: date) -> list[DailyStats]:
    rows = db.scalars(
        select(SleepDailyStats)
        .where(
            SleepDailyStats.baby_id == baby_id,
            SleepDailyStats.date >= first,
            SleepDailyStats.date <= last,
        )
        .order_by(SleepDailyStats.date)
    )
    return [DailyStats(date=r.date, **{f: getattr(r, f) for f in _FIELDS}) for r in rows]


def find_last_night(db: Session, baby: Baby, now: datetime | None = None) -> date | None:
    """The last completed night as of ``now`` (UTC), or None: where every window ends.

    Looked for among the daily rows dated from ``LAST_NIGHT_SEARCH_DAYS`` days before
    today's local date up to today, whatever window is asked for (#59); a night is over by
    ``night_settled`` (SLEEP_METRICS §6).
    """
    now = now or datetime.now(UTC)
    tz = ZoneInfo(baby.timezone)
    today = now.astimezone(tz).date()
    recent = load_daily(db, baby.id, today - timedelta(days=LAST_NIGHT_SEARCH_DAYS), today)
    open_since = db.scalar(
        select(SleepSession.start_at).where(
            SleepSession.baby_id == baby.id, SleepSession.end_at.is_(None)
        )
    )
    return last_completed_night(recent, lambda r: _settled(r, now, open_since, tz))


def window_summaries(
    db: Session, baby: Baby, now: datetime | None = None, windows: tuple[int, ...] = WINDOWS
) -> list[WindowSummary]:
    """Summaries for each window, ending with the last completed night. [] if none yet.

    Two steps (#59): first find the last completed night among the recent rows
    (``find_last_night``), then load the rows the windows need, counted back from that
    night rather than from today. Otherwise a window's first days drop out when the last
    logged night is a few days old.
    """
    end = find_last_night(db, baby, now)
    if end is None:
        return []
    rows = load_daily(db, baby.id, end - timedelta(days=max(windows) - 1), end)
    return summarize_all(rows, end, windows)
