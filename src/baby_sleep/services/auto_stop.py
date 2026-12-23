"""Automatic stop for a forgotten sleep (#29).

Someone taps SLEEP and forgets WAKE UP. There is no background job: whenever the status or
the log is read (``GET /sleep/status``, ``GET /sleep``), ``close_overdue`` first ends a
sleep that has been open longer than its limit, at ``start + limit``, marks it
``end_reason = auto_limit`` and rebuilds the stats rows once.

The limit (``auto_stop_at``) depends on:

* the baby's **age band** on the day the sleep started (``AUTO_STOP_LIMITS`` in
  ``tuning.py``; the longest limits when there is no birth date);
* **nap or night**, decided by the sleep-day rules of ``sleepstats``
  (docs/SLEEP_METRICS.md §2), never a second definition. The sleep is labelled as if it
  were still running when the night limit is up (rule 9: an open sleep is judged as it
  goes on). So a sleep started 07:00-17:00 is a nap (rule 5); one started from 17:00 is
  the night, because by then it lasts past 19:30 (rule 3), and so is one started in the
  night window, unless it is an early-morning nap after an hour awake (rule 4a). This way
  a real early bedtime (17:30) is never cut at a nap limit;
* for a sleep judged as night, also a **morning clock cap** (``AUTO_STOP_NIGHT_CLOCK_CAP``,
  09:00 local), whichever comes first: 09:00 of the morning that ends the sleep's sleep day
  (``night_clock_cap``). So a resettle forgotten at 05:30 stops at 09:00.

Only a parent's read closes a sleep: a consultant never changes the log (Yotam on PR #157).
Past its limit, a consultant is shown the sleep as the parents will see it once the stop is
saved: ending at ``auto_stop_at``, stopped automatically (``shown_as_auto_stopped``, #176,
Yotam's option 1), in the log, its day totals, the status and the exports. Nothing is saved;
before the limit it shows as running, as for the parents.

The limit is a pure function of the sleep's start, the birth date and the sleeps before
it, so both parents' phones and every read agree on it. One exception (#30): a sleep a
parent reopened with "Still asleep" after an automatic stop is stopped again
``STILL_ASLEEP_EXTRA_MIN`` after that answer (``reviewed_at``), since its usual limit has
already passed. A new automatic stop clears ``reviewed_at``, so it is asked about again.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import inspect, update
from sqlalchemy.orm import Session

from baby_sleep.clock import server_now
from baby_sleep.models import Baby, EndReason, SleepSession
from baby_sleep.services.sleep import get_open_session, lock_baby_sleeps, sleep_labels
from baby_sleep.sleepstats.daily import sleep_day_of
from baby_sleep.sleepstats.rules import RULES
from baby_sleep.sleepstats.store import refresh_for_change
from baby_sleep.tuning import (
    AUTO_STOP_LIMITS,
    AUTO_STOP_NIGHT_CLOCK_CAP,
    AUTO_STOP_NO_AGE,
    STILL_ASLEEP_EXTRA_MIN,
)


@dataclass(frozen=True)
class SleepLimits:
    """The longest a nap and a night may stay open, for one age band."""

    nap: timedelta
    night: timedelta


def completed_months(birth: date, on: date) -> int:
    """Whole months from ``birth`` to ``on``, as people count age: 4 months old from the
    day of the month the baby was born on (born 10 Mar → 4 months on 10 Jul, still 3 on
    9 Jul). A baby born on the 31st turns a month older on the last day of a shorter
    month. Never negative."""
    months = (on.year - birth.year) * 12 + (on.month - birth.month)
    # Not yet the birthday's day in this month (or the month's last day, if shorter).
    next_month = date(on.year + on.month // 12, on.month % 12 + 1, 1)
    last_day = (next_month - timedelta(days=1)).day
    if on.day < min(birth.day, last_day):
        months -= 1
    return max(months, 0)


def age_band_row[Row: tuple[int, ...]](table: tuple[Row, ...], months: int) -> Row:
    """The row of an age table (``tuning.py``: each row starts with "from this age in
    completed months", youngest first, the first at 0) that a baby ``months`` old is in:
    the last row whose starting age it has reached. Shared by the automatic stop (#29) and
    "Did you forget to log a sleep?" (#30)."""
    return [row for row in table if row[0] <= months][-1]


def age_in_months(baby: Baby, at: datetime) -> int | None:
    """The baby's age in completed months on ``at``'s local date (UTC in, the baby's time
    zone for the date), or None without a birth date."""
    if baby.birth_date is None:
        return None
    # Birth dates are stored as midnight UTC (family.birth_date_to_dt): the date itself.
    birth = baby.birth_date.date()
    return completed_months(birth, at.astimezone(ZoneInfo(baby.timezone)).date())


def limits_for_age(months: int | None) -> SleepLimits:
    """The nap and night limits for a baby ``months`` old (completed months), from
    ``tuning.AUTO_STOP_LIMITS``; ``None`` (no birth date) gives ``AUTO_STOP_NO_AGE``."""
    if months is None:
        nap, night = AUTO_STOP_NO_AGE
    else:
        _, nap, night = age_band_row(AUTO_STOP_LIMITS, months)
    return SleepLimits(nap=timedelta(minutes=nap), night=timedelta(minutes=night))


def limits_for_sleep(baby: Baby, start: datetime) -> SleepLimits:
    """The limits for a sleep of ``baby`` that started at ``start`` (UTC): the age band
    on the start's local date, in the baby's time zone."""
    return limits_for_age(age_in_months(baby, start))


def night_clock_cap(baby: Baby, start: datetime) -> datetime:
    """The morning clock cap for a night sleep that started at ``start`` (UTC):
    ``AUTO_STOP_NIGHT_CLOCK_CAP`` (09:00) local, on the morning that ends the start's sleep
    day (SLEEP_METRICS §2). A start before 07:00 belongs to the previous sleep day, so its
    cap is 09:00 the same date; a later start (a night from 17:00, or 19:00-24:00) gets
    09:00 the next date. Built from the local clock time, so on a daylight-saving night the
    real hours differ (rule 8). Always after the start: if a cap set earlier than 07:00
    would fall before it, the next day's is used."""
    tz = ZoneInfo(baby.timezone)
    cap_time = time.fromisoformat(AUTO_STOP_NIGHT_CLOCK_CAP)
    morning = sleep_day_of(start.astimezone(tz), RULES) + timedelta(days=1)
    cap = datetime.combine(morning, cap_time, tzinfo=tz).astimezone(UTC)
    if cap <= start:
        cap = datetime.combine(morning + timedelta(days=1), cap_time, tzinfo=tz).astimezone(UTC)
    return cap


def auto_stop_at(db: Session, baby: Baby, sleep: SleepSession) -> datetime:
    """When ``sleep`` is (or, if it were open, would be) stopped automatically: start + the
    nap or night limit of the baby's age band (UTC). Nap or night comes from ``sleepstats``
    with the sleeps before it as context (see the module docstring). Only the start counts,
    so a finished sleep gets the time it would stop at if reopened (#117's reopen checks it).

    A sleep with ``reviewed_at`` set (reopened with "Still asleep", #30) stops
    ``STILL_ASLEEP_EXTRA_MIN`` after that answer instead, if that is later.
    """
    limits = limits_for_sleep(baby, sleep.start_at)
    # Labelled as an open sleep still running when the night limit is up (rule 9): a copy
    # with no end, never added to the session, so a finished sleep is judged the same way.
    as_open = SleepSession(id=sleep.id, baby_id=sleep.baby_id, start_at=sleep.start_at)
    label = sleep_labels(db, baby, [as_open], now=sleep.start_at + limits.night)[sleep.id]
    if not label.night:
        usual = sleep.start_at + limits.nap
    else:
        usual = min(sleep.start_at + limits.night, night_clock_cap(baby, sleep.start_at))
    if sleep.reviewed_at is None:
        return usual
    return max(usual, sleep.reviewed_at + timedelta(minutes=STILL_ASLEEP_EXTRA_MIN))


def _auto_stop_values(end: datetime) -> dict[str, object]:
    """The values an automatic stop at ``end`` gives a sleep. One place, so the stop that is
    saved (``close_overdue``) and the one only shown to a consultant (#176) always agree."""
    # reviewed_at cleared: a new automatic stop gets its own "Was this right?" (#30).
    return {
        "end_at": end,
        "end_reason": EndReason.AUTO_LIMIT,
        "ended_by_id": None,
        "reviewed_at": None,
    }


def shown_as_auto_stopped(
    db: Session, baby: Baby, rows: list[SleepSession], now: datetime | None = None
) -> list[SleepSession]:
    """``rows`` as the parents will see them once an overdue sleep's automatic stop is saved
    (#176): an open sleep past its ``auto_stop_at`` is replaced by a copy ended then, with the
    same values ``close_overdue`` writes. For a consultant, whose read never writes.

    The copy is a new object, never added to the database session, so nothing is saved
    (not even by a later flush or commit) and the loaded sleep itself stays open. Every
    other row, and an open sleep still within its limit, comes back as it is.
    """
    now = now or server_now()
    shown: list[SleepSession] = []
    for row in rows:
        end = auto_stop_at(db, baby, row) if row.end_at is None else None
        if end is None or now < end:  # finished, or still within its limit
            shown.append(row)
            continue
        columns = {a.key: getattr(row, a.key) for a in inspect(SleepSession).column_attrs}
        shown.append(SleepSession(**{**columns, **_auto_stop_values(end)}))
    return shown


def _lock_open(db: Session, sleep_id: uuid.UUID) -> SleepSession | None:
    """The sleep read again under a row lock (FOR UPDATE on Postgres; SQLite ignores it
    but runs one writer at a time), with what is saved now, or None if it was deleted.
    Its own function so the tests can hand back an out-of-date copy."""
    return db.get(SleepSession, sleep_id, with_for_update=True, populate_existing=True)


def close_overdue(db: Session, baby: Baby, now: datetime | None = None) -> SleepSession | None:
    """End the baby's open sleep at ``start + limit`` if that time has passed (#29).

    Returns the sleep it stopped, or None (nothing open, not overdue yet, or another
    request stopped or changed it first). Safe with two parents reading at once:

    1. a plain read first, so the usual read (nothing overdue) takes no lock;
    2. when overdue, the row is read again under a row lock, the limit worked out again
       from what is saved now (the start may have just been edited), and
    3. the baby's sleep lock is taken too (#299: the stats rebuild then waits for any
       other save of this baby), and the end is written with a conditional update, only
       while the row is still open with that start. If another request got there first,
       nothing changes and the stats aren't rebuilt a second time.

    The stats rows of the days the sleep touched are rebuilt once, in the same
    transaction, as after a WAKE UP (SLEEP_METRICS §8).
    """
    now = now or server_now()
    current = get_open_session(db, baby.id)
    if current is None or now < auto_stop_at(db, baby, current):
        return None
    return _close_seen_overdue(db, baby, current, now)


def _close_seen_overdue(
    db: Session, baby: Baby, current: SleepSession, now: datetime
) -> SleepSession | None:
    """Steps 2 and 3 of ``close_overdue``, for a caller whose plain read has already seen
    ``current`` overdue at ``now``."""
    fresh = _lock_open(db, current.id)
    end = auto_stop_at(db, baby, fresh) if fresh is not None and fresh.end_at is None else None
    if fresh is None or end is None or now < end:
        db.rollback()  # release the lock; nothing to do
        return None
    # The baby's sleep lock after the row's (its lock order), so the stats rebuild below
    # waits for any other save of this baby (#299). Only here, once the sleep is overdue:
    # the usual read takes no lock.
    lock_baby_sleeps(db, baby.id)
    done = db.execute(
        update(SleepSession)
        .where(
            SleepSession.id == fresh.id,
            SleepSession.end_at.is_(None),
            SleepSession.start_at == fresh.start_at,
        )
        .values(**_auto_stop_values(end))
        .execution_options(synchronize_session=False)
    )
    if done.rowcount != 1:  # type: ignore[attr-defined]  # stopped or changed meanwhile
        db.rollback()
        return None
    # The update bypassed the loaded object: reload it, or the stats rebuild below would
    # still see it open (the session hands back the object it already holds).
    db.expire(fresh)
    refresh_for_change(db, baby, (fresh.start_at, end))
    db.commit()
    db.refresh(fresh)
    return fresh


@dataclass(frozen=True)
class OpenSleepNow:
    """The baby's open sleep as ``GET /sleep/status`` reports it (see ``open_sleep_now``)."""

    running: SleepSession | None  # still open, within its limit
    stops_at: datetime | None  # ``running``'s automatic stop time
    shown_stopped_at: datetime | None  # for a consultant: an overdue sleep, shown ended here


def open_sleep_now(
    db: Session, baby: Baby, *, may_stop: bool, now: datetime | None = None
) -> OpenSleepNow:
    """The open sleep and its automatic stop time for the status read, working that time out
    once (#159): it labels the sleeps around it with the sleepstats rules.

    An overdue sleep is stopped first when ``may_stop`` (a parent's read, #29), and checked
    again under the row lock there, as in ``close_overdue``. For a consultant
    (``may_stop`` False) nothing is saved: the sleep is reported as ended at its automatic
    stop (``shown_stopped_at``), as the parents will see it (#176).
    """
    now = now or server_now()
    current = get_open_session(db, baby.id)
    end = auto_stop_at(db, baby, current) if current is not None else None
    if current is None or end is None or now < end:
        return OpenSleepNow(running=current, stops_at=end, shown_stopped_at=None)
    if not may_stop:
        return OpenSleepNow(running=None, stops_at=None, shown_stopped_at=end)
    _close_seen_overdue(db, baby, current, now)
    # Stopped, here or by the other parent's read. Rarely still open: its start was edited
    # meanwhile, so it has a new stop time.
    current = get_open_session(db, baby.id)
    end = auto_stop_at(db, baby, current) if current is not None else None
    return OpenSleepNow(running=current, stops_at=end, shown_stopped_at=None)
