"""Sleep log operations.

Every change to a finished sleep also rebuilds the affected rows of ``sleep_daily_stats``
in the same transaction (see baby_sleep.sleepstats).
"""

import uuid
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from baby_sleep.models import Baby, Comment, SleepSession, SleepSource, User
from baby_sleep.sleepstats.daily import (
    Interval,
    SleepLabel,
    label_sleeps,
    night_window,
    sleep_day_of,
)
from baby_sleep.sleepstats.store import refresh_for_change


class SleepError(Exception):
    """A request that conflicts with the current sleep state."""


def _now() -> datetime:
    return datetime.now(UTC)


# The same messages for the same mistake on every path (start, stop, edit), so the app
# can show them as they are in the "Earlier…" sheet.
START_IN_FUTURE = "Start time cannot be in the future"
END_IN_FUTURE = "Wake-up time cannot be in the future"


def _reject_future(at: datetime | None, message: str) -> None:
    """Refuse a time later than the server's clock (UTC); ``None`` means "now" and passes.

    Strict, with no tolerance for a phone clock that runs fast: a wake-up in the future
    would block the main button until then (issue #11). Manual add has the same rule in
    ``SleepManualCreate``.
    """
    if at is not None and at > _now():
        raise SleepError(message)


def get_open_session(db: Session, baby_id: uuid.UUID) -> SleepSession | None:
    return db.scalar(
        select(SleepSession).where(SleepSession.baby_id == baby_id, SleepSession.end_at.is_(None))
    )


def get_last_finished(db: Session, baby_id: uuid.UUID) -> SleepSession | None:
    return db.scalar(
        select(SleepSession)
        .where(SleepSession.baby_id == baby_id, SleepSession.end_at.is_not(None))
        .order_by(SleepSession.end_at.desc())
        .limit(1)
    )


def _check_overlap(
    db: Session,
    baby_id: uuid.UUID,
    start: datetime,
    end: datetime | None,
    exclude_id: uuid.UUID | None = None,
) -> None:
    """Reject a sleep that overlaps another one for the same baby."""
    far_future = datetime(9999, 1, 1, tzinfo=UTC)
    end = end or far_future
    q = select(SleepSession).where(
        SleepSession.baby_id == baby_id,
        SleepSession.start_at < end,
        (SleepSession.end_at.is_(None)) | (SleepSession.end_at > start),
    )
    if exclude_id is not None:
        q = q.where(SleepSession.id != exclude_id)
    clash = db.scalar(q.limit(1))
    if clash is not None:
        raise SleepError("Overlaps an existing sleep entry")


def start_sleep(
    db: Session, baby: Baby, user: User, at: datetime | None = None, notes: str | None = None
) -> SleepSession:
    if get_open_session(db, baby.id) is not None:
        raise SleepError("Baby is already sleeping")
    _reject_future(at, START_IN_FUTURE)
    start = at or _now()
    _check_overlap(db, baby.id, start, None)
    session = SleepSession(
        baby_id=baby.id,
        start_at=start,
        source=SleepSource.BUTTON,
        notes=notes,
        created_by_id=user.id,
    )
    db.add(session)
    try:
        db.commit()
    except IntegrityError as e:  # the other parent pressed start at the same moment
        db.rollback()
        raise SleepError("Baby is already sleeping") from e
    db.refresh(session)
    return session


def stop_sleep(db: Session, baby: Baby, user: User, at: datetime | None = None) -> SleepSession:
    session = get_open_session(db, baby.id)
    if session is None:
        raise SleepError("Baby is not sleeping")
    _reject_future(at, END_IN_FUTURE)
    end = at or _now()
    if end <= session.start_at:
        raise SleepError("Wake-up time must be after the sleep start")
    session.end_at = end
    session.ended_by_id = user.id
    db.flush()
    refresh_for_change(db, baby, (session.start_at, end))
    db.commit()
    db.refresh(session)
    return session


def add_manual(
    db: Session, baby: Baby, user: User, start: datetime, end: datetime, notes: str | None
) -> SleepSession:
    _check_overlap(db, baby.id, start, end)
    session = SleepSession(
        baby_id=baby.id,
        start_at=start,
        end_at=end,
        source=SleepSource.MANUAL,
        notes=notes,
        created_by_id=user.id,
    )
    db.add(session)
    db.flush()
    refresh_for_change(db, baby, (start, end))
    db.commit()
    db.refresh(session)
    return session


def update_session(
    db: Session,
    session: SleepSession,
    start: datetime | None,
    end: datetime | None,
    notes: str | None,
) -> SleepSession:
    # Only the times sent in this request are checked, so editing the notes of an older
    # entry still works even if it was saved with a future time before this rule.
    _reject_future(start, START_IN_FUTURE)
    _reject_future(end, END_IN_FUTURE)
    new_start = start or session.start_at
    new_end = end if end is not None else session.end_at
    if new_end is not None and new_end <= new_start:
        raise SleepError("end_at must be after start_at")
    _check_overlap(db, session.baby_id, new_start, new_end, exclude_id=session.id)
    old = (session.start_at, session.end_at)
    session.start_at = new_start
    session.end_at = new_end
    if notes is not None:
        session.notes = notes
    db.flush()
    baby = db.get(Baby, session.baby_id)
    if baby is not None:
        refresh_for_change(db, baby, old, (new_start, new_end))
    db.commit()
    db.refresh(session)
    return session


def delete_session(db: Session, session: SleepSession) -> None:
    baby = db.get(Baby, session.baby_id)
    span = (session.start_at, session.end_at)
    db.delete(session)
    db.flush()
    if baby is not None:
        refresh_for_change(db, baby, span)
    db.commit()


def list_sessions(
    db: Session,
    baby_id: uuid.UUID,
    since: datetime | None = None,
    until: datetime | None = None,
    limit: int = 200,
) -> list[SleepSession]:
    q = select(SleepSession).where(SleepSession.baby_id == baby_id)
    if since is not None:
        q = q.where((SleepSession.end_at.is_(None)) | (SleepSession.end_at >= since))
    if until is not None:
        q = q.where(SleepSession.start_at < until)
    q = q.order_by(SleepSession.start_at.desc()).limit(limit)
    return list(db.scalars(q))


def sleep_labels(
    db: Session, baby: Baby, rows: list[SleepSession], now: datetime | None = None
) -> dict[uuid.UUID, SleepLabel]:
    """Sleep day and night/nap of each sleep in ``rows``, keyed by sleep id (#14).

    The labels come from ``sleepstats.label_sleeps``, never a second definition. A label
    can depend on sleeps outside the page, so they are read as context too, in one query
    (a page cut by ``until`` or ``limit`` may leave them out):

    * after the newest row, up to the end of its night window: whether a late catnap is
      night depends on the sleeps after it (SLEEP_METRICS §2, rule 3), and catnaps chain;
    * before the oldest row, back to 19:00 of its sleep day (every sleep that ends after
      then): a 04:00-07:00 sleep is a nap only after 60+ min awake since the night's last
      sleep ended, or since 04:00 if later (rule 4a), so an early nap at the bottom of a
      page needs that night.

    An ongoing sleep is labelled as if it ended ``now`` (rule 9). Accepted gap: an ongoing
    sleep that started 17:00-19:00 reads as a nap until it lasts past 19:30 (rule 3),
    although rule 9 would call it night from 19:00; it corrects itself within 30 minutes.
    """
    if not rows:
        return {}
    now = now or _now()
    tz = ZoneInfo(baby.timezone)
    newest = max(rows, key=lambda r: r.start_at)
    oldest = min(rows, key=lambda r: r.start_at)
    _, window_end = night_window(sleep_day_of(newest.start_at.astimezone(tz)), tz)
    window_start, _ = night_window(sleep_day_of(oldest.start_at.astimezone(tz)), tz)
    outside = db.scalars(
        select(SleepSession).where(
            SleepSession.baby_id == baby.id,
            ((SleepSession.start_at > newest.start_at) & (SleepSession.start_at < window_end))
            | ((SleepSession.start_at < oldest.start_at) & (SleepSession.end_at > window_start)),
        )
    )
    in_page = {r.id for r in rows}
    context = [*rows, *(r for r in outside if r.id not in in_page)]
    intervals = {r.id: Interval(r.start_at, r.end_at or max(now, r.start_at)) for r in context}
    labels = label_sleeps(list(intervals.values()), tz)
    return {r.id: labels[intervals[r.id]] for r in rows}


def comment_counts(db: Session, sleep_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    if not sleep_ids:
        return {}
    rows = db.execute(
        select(Comment.sleep_session_id, func.count())
        .where(Comment.sleep_session_id.in_(sleep_ids))
        .group_by(Comment.sleep_session_id)
    ).all()
    return {sid: n for sid, n in rows if sid is not None}
