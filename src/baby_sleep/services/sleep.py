"""Sleep log operations.

Every change to a finished sleep also rebuilds the affected rows of ``sleep_daily_stats``
in the same transaction (see baby_sleep.sleepstats).
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from baby_sleep.clock import server_now
from baby_sleep.models import (
    Baby,
    Comment,
    EndReason,
    FellAsleepHow,
    FellAsleepWhere,
    SleepSession,
    SleepSource,
    User,
)
from baby_sleep.sleepstats.daily import (
    Interval,
    SleepLabel,
    label_sleeps,
    night_window,
    sleep_day_of,
)
from baby_sleep.sleepstats.store import refresh_for_change
from baby_sleep.tuning import AT_AUTO_STOP_TOLERANCE_S

# Fixed codes for the refusals the Add / Edit sheet can get (#112), so the app shows its own
# translated words instead of the English text below. "Add several"
# (``schemas.SleepBulkProblem.type``) reuses this list, so both screens share the codes and
# their translations. The other
# refusals have no code yet (#163 may add them, for the big button's text matching).
SleepRefusalCode = Literal[
    "start_in_future", "end_in_future", "end_before_start", "overlaps_existing"
]
# Every code a 409 can carry: the sheet's four above, plus the big button's own. Kept apart
# from ``SleepRefusalCode`` because "Add several" can never get these.
#   different_sleep_open: a WAKE UP kept on the phone names the sleep the parent saw running,
#   and another sleep is open now (the other parent ended that one and started a new one
#   while this phone was offline; Yotam on #231). The waiting tap is then not saved.
#   review_too_old: an answer to "Was this right?" about an automatic stop older than the
#   lookback (services/prompts.py REVIEW_TOO_OLD, #245); the app shows its own toast.
AnyRefusalCode = Literal[SleepRefusalCode, "different_sleep_open", "review_too_old"]


class SleepError(Exception):
    """A request that conflicts with the current sleep state (409).

    ``str(error)`` is the English text (the API's ``detail``); ``code`` is the fixed code the
    app translates, or None for a refusal that has none yet.
    """

    def __init__(self, message: str, code: AnyRefusalCode | None = None) -> None:
        super().__init__(message)
        self.code = code


def _now() -> datetime:
    """The server's clock, to whole milliseconds like a phone's time (#192)."""
    return server_now()


# The same messages for the same mistake on every path (start, stop, edit, reopen, undo),
# so the app can show them as they are (the "Earlier…" sheet, the toast, the log); the Add /
# Edit sheet shows its own words for the ones with a code (``SleepRefusalCode``, #112). The big
# button in app.js also tells the start/stop ones apart by their text (#16), so a change here
# fails tests/test_tap_time_retry.py until app.js is changed with it.
START_IN_FUTURE = "Start time cannot be in the future"
END_IN_FUTURE = "Wake-up time cannot be in the future"
ALREADY_SLEEPING = "Baby is already sleeping"
NOT_SLEEPING = "Baby is not sleeping"
WAKE_BEFORE_START = "Wake-up time must be after the sleep start"
OVERLAPS = "Overlaps an existing sleep entry"
NOT_MOST_RECENT_REOPEN = "Only the most recent sleep can be reopened"
NOT_MOST_RECENT_UNDO = "Only the most recent sleep can be undone"
HAS_CONTENT = "This sleep has a note or comments"
TOO_LONG_TO_DISCARD = "Only a sleep shorter than a minute can be undone"
STILL_OPEN = "Only a finished sleep can be undone"
# An edit made while the sleep looked open, after it ended meanwhile (an automatic stop from
# the other phone, or their WAKE UP, #159). The app matches it (SLEEP_ENDED_MEANWHILE in app.js).
SLEEP_ENDED_MEANWHILE = "This sleep has already ended"
PAST_AUTO_STOP = "This sleep is past its automatic stop time; edit its end time instead"
# A WAKE UP that names a sleep (``sleep_id``) while another one is open (code above).
DIFFERENT_SLEEP_OPEN = "A different sleep is running now"


# Where/how the baby fell asleep (#21), by column name: only the tags a request sent
# (``SleepTags.tag_changes``); a value of None clears that tag.
TagChanges = dict[str, FellAsleepWhere | FellAsleepHow | None]
TAG_COLUMNS = ("fell_asleep_where", "fell_asleep_how")


def _apply_tags(session: SleepSession, tags: TagChanges | None) -> None:
    """Set the where/how tags given in ``tags`` on ``session``; the others stay as they are.

    The tags don't change any sleep number, so no stats row needs rebuilding for them.
    """
    for name, value in (tags or {}).items():
        if name not in TAG_COLUMNS:  # a programming error, never user input (schemas forbid it)
            raise ValueError(f"Not a sleep tag: {name}")
        setattr(session, name, value)


def _reject_future(at: datetime | None, message: str, code: SleepRefusalCode) -> None:
    """Refuse a time later than the server's clock (UTC); ``None`` means "now" and passes.

    Strict, with no tolerance for a phone clock that runs fast: a wake-up in the future
    would block the main button until then (issue #11). Manual add has the same rule in
    ``SleepManualCreate``.
    """
    if at is not None and at > _now():
        raise SleepError(message, code)


def get_open_session(db: Session, baby_id: uuid.UUID, *, lock: bool = False) -> SleepSession | None:
    """The baby's open (ongoing) sleep, or None. ``lock``: read it under a row lock, with
    what is saved now (FOR UPDATE on Postgres), so a concurrent automatic stop (#29) and
    this change can't both write it."""
    q = select(SleepSession).where(SleepSession.baby_id == baby_id, SleepSession.end_at.is_(None))
    if lock:
        q = q.with_for_update().execution_options(populate_existing=True)
    return db.scalar(q)


def lock_baby_sleeps(db: Session, baby_id: uuid.UUID) -> None:
    """Take the baby's sleep lock until this transaction ends: every save that checks for an
    overlap or rebuilds the stats calls it first, so those saves run one at a time per baby
    (#155, #299).

    Who takes it: SLEEP (``start_sleep``), manual add and time edits (``_check_overlap``),
    "Add several" (``sleep_bulk.add_bulk``), the file upload that saves
    (``sleep_import``), a reopen (``reopen_session``, #415), WAKE UP (``stop_sleep``),
    delete and Undo (``delete_session``, ``discard_session``) and the automatic stop
    (``auto_stop._close_seen_overdue``), #299.

    Without it, two saves at the same moment (both parents, or a request resent by a proxy)
    could both read the log before either saved, both pass the overlap check, and both save:
    overlapping copies that count twice in the stats. Now the second one waits here until
    the first has committed, then reads the log with the first one's sleep in it (Postgres
    runs each statement on what is saved at that moment, "read committed").

    The lock is the baby's own row, ``SELECT ... FOR NO KEY UPDATE`` on Postgres
    (``key_share=True``): it makes only other sleep saves of the same baby wait. Other babies
    are never blocked, and neither are inserts that merely point at the baby (a comment, a
    prompt answer, a sleep saved by a path that takes no lock), which a plain FOR UPDATE
    would also hold up. Calling it twice in one transaction is harmless.

    Why the stats need it too (#299): a save rebuilds the stats rows of the sleep days it
    touched by delete-then-insert (``sleepstats.store.refresh_for_change``). Two saves of one
    baby on the same sleep day rebuilding at once could both insert that day's row (a 500 on
    ``uq_sleep_daily_stats_baby_date``) or build it without the other's sleep (stale stats).
    Under this lock the second rebuild starts after the first has committed and sees it.

    Lock order: a writer that also locks a sleep row (an edit, a reopen, WAKE UP, delete,
    Undo, the automatic stop) locks that row first, then the baby. Every writer keeps this
    order, so two of them can never wait for each other.

    SQLite (local only) ignores row locks; it already writes one transaction at a time, so
    there the race stays possible but only within the few milliseconds between check and
    write, as before.
    """
    db.execute(select(Baby.id).where(Baby.id == baby_id).with_for_update(key_share=True))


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
    """Reject a sleep that overlaps another one for the same baby.

    Takes the baby's sleep lock first (``lock_baby_sleeps``), so a save at the same moment
    can't slip in between this check and the caller's write (#155).
    """
    lock_baby_sleeps(db, baby_id)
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
        raise SleepError(OVERLAPS, "overlaps_existing")


def start_sleep(
    db: Session, baby: Baby, user: User, at: datetime | None = None, notes: str | None = None
) -> SleepSession:
    # The lock before the "already sleeping" check, not only before the overlap check: a
    # SLEEP that waited for the other parent's SLEEP must still say "already sleeping" (the
    # app matches those words), not "overlaps" (#155).
    lock_baby_sleeps(db, baby.id)
    if get_open_session(db, baby.id) is not None:
        raise SleepError(ALREADY_SLEEPING)
    _reject_future(at, START_IN_FUTURE, "start_in_future")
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
        raise SleepError(ALREADY_SLEEPING) from e
    db.refresh(session)
    return session


def stop_sleep(
    db: Session,
    baby: Baby,
    user: User,
    at: datetime | None = None,
    tags: TagChanges | None = None,
    at_limit: bool = False,
    sleep_id: uuid.UUID | None = None,
) -> SleepSession:
    """WAKE UP: end the open sleep at ``at`` (or now), ``end_reason = button``, setting any
    tags sent (#21). When the late WAKE UP popup's "At the automatic stop time" (#157) says
    so with ``at_limit`` and ``at`` is that time, it is ``auto_limit`` instead, so the end
    gets "Was this right?" (#30, #189).

    ``sleep_id``: the sleep the parent saw running when they tapped, sent by a WAKE UP that
    waited on the phone (the offline queue, #26). When another sleep is open now, the tap is
    refused (``different_sleep_open``), so a WAKE UP synced hours late never ends the other
    parent's newer sleep (Yotam on #231). Left out (online taps, older app versions): any
    open sleep, as before.

    It never replaces an automatic stop (#29, Yotam on PR #157): when the app already
    stopped the sleep, this is "not sleeping" like any other WAKE UP with nothing open, and
    the app offers to fix the end through the normal edit. The open sleep is read under a
    row lock, so a WAKE UP and an automatic stop at the same moment can't both write. Then
    the baby's sleep lock (in its lock order), so the stats rebuild waits for any other save
    of this baby (#299).
    """
    session = get_open_session(db, baby.id, lock=True)
    if session is None:
        raise SleepError(NOT_SLEEPING)
    lock_baby_sleeps(db, baby.id)
    if sleep_id is not None and session.id != sleep_id:
        raise SleepError(DIFFERENT_SLEEP_OPEN, "different_sleep_open")
    _reject_future(at, END_IN_FUTURE, "end_in_future")
    end = at or _now()
    if end <= session.start_at:
        raise SleepError(WAKE_BEFORE_START, "end_before_start")
    # The reason is worked out before the end is set: _at_auto_stop reads the database, and
    # that read flushes pending changes first. A flushed end without its reason is refused
    # by the check "finished <=> has a reason" (#158).
    reason = (
        EndReason.AUTO_LIMIT
        if at_limit and _at_auto_stop(db, baby, session, at)
        else EndReason.BUTTON
    )
    session.end_at = end
    session.end_reason = reason
    session.ended_by_id = user.id
    session.reviewed_at = None  # a "Still asleep" time (#30) means nothing once it has ended
    _apply_tags(session, tags)
    db.flush()
    refresh_for_change(db, baby, (session.start_at, end))
    db.commit()
    db.refresh(session)
    return session


def _at_auto_stop(db: Session, baby: Baby, session: SleepSession, at: datetime | None) -> bool:
    """Whether the time the late WAKE UP popup's "At the automatic stop time" (#157) sent is
    still the sleep's automatic stop time. That end is the app's guess, not a time anyone saw,
    so it is saved as ``auto_limit`` and gets "Was this right?" (#30, Yotam on PR #179).

    Only asked when the popup said so (``at_limit``, #189): matching the time alone also
    caught a live WAKE UP tapped within a second of the limit, or a typed wake-up equal to it.
    It is still checked, because the limit may have moved while the popup was open (the other
    parent edited the start): the time sent is then a plain one. Must run before
    ``reviewed_at`` is cleared, so a sleep reopened with "Still asleep" is matched against its
    new limit (counted from the answer), not the old one."""
    if at is None:
        return False
    # Imported here: auto_stop builds on this module.
    from baby_sleep.services.auto_stop import auto_stop_at

    gap = abs(at - auto_stop_at(db, baby, session))
    return gap < timedelta(seconds=AT_AUTO_STOP_TOLERANCE_S)


def add_manual(
    db: Session,
    baby: Baby,
    user: User,
    start: datetime,
    end: datetime,
    notes: str | None,
    tags: TagChanges | None = None,
) -> SleepSession:
    """Add a finished sleep typed in afterwards, with its tags if given (#21)."""
    _check_overlap(db, baby.id, start, end)
    session = SleepSession(
        baby_id=baby.id,
        start_at=start,
        end_at=end,
        source=SleepSource.MANUAL,
        end_reason=EndReason.MANUAL,
        notes=notes,
        created_by_id=user.id,
    )
    _apply_tags(session, tags)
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
    tags: TagChanges | None = None,
) -> SleepSession:
    """Change a sleep's times, note and/or tags; anything not sent stays as it is.

    ``notes``: None keeps the note (not sent, or the auto-stop answer in ``prompts.py``);
    ``""`` or only spaces clear it, stored as null (#271); other text replaces it.
    ``tags`` holds only the where/how tags the request sent: None there clears a tag (#21).

    The row is read again under a row lock first (as in ``reopen_session``), so every check
    runs on what is saved now. Otherwise an edit of an open sleep's start could race an
    automatic stop from the other phone (#159): the edit would write only the new start,
    and a start after the automatic end failed the end > start CHECK with a 500. Now an
    edit of a sleep that was open when it was loaded, has ended since, and sends no end of
    its own is refused with ``SLEEP_ENDED_MEANWHILE`` (409): the parent was looking at a
    running sleep, so the app says it has ended and shows the status again.
    """
    # Before the re-read: populate_existing refreshes this same object in place.
    was_open = session.end_at is None
    session = lock_again(db, session)
    if was_open and session.end_at is not None and end is None:
        raise SleepError(SLEEP_ENDED_MEANWHILE)
    # Only the times sent in this request are checked, so editing the notes of an older
    # entry still works even if it was saved with a future time before this rule.
    _reject_future(start, START_IN_FUTURE, "start_in_future")
    _reject_future(end, END_IN_FUTURE, "end_in_future")
    new_start = start or session.start_at
    new_end = end if end is not None else session.end_at
    if new_end is not None and new_end <= new_start:
        # The same words and code as Add and WAKE UP (#112), not the field names.
        raise SleepError(WAKE_BEFORE_START, "end_before_start")
    old = (session.start_at, session.end_at)
    # A note or tag change (e.g. each where/how chip, #21) moves no time: no overlap to check
    # and no stats row to rebuild.
    times_changed = (new_start, new_end) != old
    if times_changed:
        _check_overlap(db, session.baby_id, new_start, new_end, exclude_id=session.id)
    # A new end time typed in makes the sleep "manual" (#29), also for one that was ended
    # by WAKE UP or stopped automatically. Editing only the start or the note keeps how it
    # ended (the app's edit sheet sends the end unchanged then).
    if new_end is None:
        session.end_reason = None
    elif new_end != session.end_at:
        session.end_reason = EndReason.MANUAL
        if session.end_at is None:
            session.reviewed_at = None  # ending an open sleep: as for WAKE UP (#30)
    session.start_at = new_start
    session.end_at = new_end
    if notes is not None:
        # A blank note is no note: null, so the log, the export and the delete warning agree.
        session.notes = notes if notes.strip() else None
    _apply_tags(session, tags)
    db.flush()
    baby = db.get(Baby, session.baby_id)
    if baby is not None and times_changed:
        refresh_for_change(db, baby, old, (new_start, new_end))
    db.commit()
    db.refresh(session)
    return session


def lock_again(db: Session, session: SleepSession) -> SleepSession:
    """``session`` read again from the database under a row lock (SELECT ... FOR UPDATE),
    refreshed in place, so the checks that follow see what the other parent saved meanwhile.
    Refused with "Sleep entry not found" when the row was deleted meanwhile. For an edit, a
    reopen and a discard (#129: each wrote this out). SQLite ignores FOR UPDATE but runs one
    writer at a time."""
    fresh = db.get(SleepSession, session.id, with_for_update=True, populate_existing=True)
    if fresh is None:
        raise SleepError("Sleep entry not found")
    return fresh


def delete_session(db: Session, session: SleepSession) -> None:
    """Delete a sleep (the log's Delete, after its confirmation) and rebuild the stats of
    the days it touched.

    The row is locked first, then the baby (``lock_baby_sleeps``, its lock order), so the
    rebuild waits for any other save of this baby (#299). A sleep the other parent deleted
    meanwhile is already gone, as asked: nothing more to do (the request still answers 204).
    """
    try:
        fresh = lock_again(db, session)
    except SleepError:
        db.rollback()
        return
    lock_baby_sleeps(db, fresh.baby_id)
    _delete_locked(db, fresh)


def _delete_locked(db: Session, session: SleepSession) -> None:
    """Delete ``session``, whose row and baby the caller has locked, then rebuild the stats
    of the days it touched and commit."""
    baby = db.get(Baby, session.baby_id)
    span = (session.start_at, session.end_at)
    db.delete(session)
    db.flush()
    if baby is not None:
        refresh_for_change(db, baby, span)
    db.commit()


# A sleep this short is a mistaken tap (#76): SLEEP then WAKE UP a second later. Only such a
# sleep may be removed by the toast's Undo; deleting any other goes through the log's
# confirmation (#18). The app offers Undo with the same minute (MISTAP_MINUTES in
# static/tuning.js). Not a stats rule: a sleep that is kept counts as it is (sleepstats unchanged).
MISTAP_MAX = timedelta(minutes=1)


def has_later_sleep(db: Session, session: SleepSession) -> bool:
    """Whether the baby has a sleep that starts after this one (manual entries included)."""
    later = db.scalar(
        select(SleepSession.id)
        .where(
            SleepSession.baby_id == session.baby_id,
            SleepSession.start_at > session.start_at,
            SleepSession.id != session.id,
        )
        .limit(1)
    )
    return later is not None


def reopen_refusal(
    db: Session,
    baby: Baby | None,
    session: SleepSession,
    still_asleep_at: datetime | None = None,
) -> str | None:
    """Why ``session`` can't be reopened now (the 409 message), or None if it can.

    The one rule for "Still asleep: reopen" (#18): ``reopen_session`` refuses with this
    message, and the log marks each row with ``can_reopen`` from it (#175), so the app offers
    the button exactly when the server would accept it and never copies the rule. Refused:
    * the sleep is open, or another one is (only one may be open);
    * a later sleep exists (reopening this one would overlap it);
    * its automatic stop time has passed (QA and review on #29): reopened, the next read would
      end it again at once and replace a typed or WAKE UP end with the limit, so the parent
      edits the end instead. A wake-up tapped by mistake a few minutes ago is still allowed.

    ``still_asleep_at``: the "Still asleep" answer's time (#30); the automatic stop then counts
    from it, as ``reopen_session`` stores it. None (the log's button) is a plain reopen: the
    usual limit applies, whatever ``reviewed_at`` the sleep has now. Reads only, changes nothing.
    """
    if session.end_at is None or get_open_session(db, session.baby_id) is not None:
        return ALREADY_SLEEPING
    if has_later_sleep(db, session):
        return NOT_MOST_RECENT_REOPEN
    if baby is None:
        return None
    # Imported here: auto_stop builds on this module.
    from baby_sleep.services.auto_stop import auto_stop_at

    # Judged as the sleep would be once reopened: a copy with the reviewed_at the reopen
    # saves, never added to the database session, so the sleep itself is untouched.
    as_reopened = SleepSession(
        id=session.id,
        baby_id=session.baby_id,
        start_at=session.start_at,
        reviewed_at=still_asleep_at,
    )
    # The answer's own time for "Still asleep", so the request uses one clock.
    if (still_asleep_at or _now()) >= auto_stop_at(db, baby, as_reopened):
        return PAST_AUTO_STOP
    return None


def reopen_session(
    db: Session, session: SleepSession, still_asleep_at: datetime | None = None
) -> SleepSession:
    """Clear the end time of the baby's most recent sleep: the baby is still asleep (#18).

    ``still_asleep_at``: the parent answered "Still asleep" to "Was this right?" after an
    automatic stop (#30). It is stored as ``reviewed_at``, so the automatic stop counts again
    from it (``auto_stop.auto_stop_at``) and the reopen is allowed although the usual limit
    has passed. A plain reopen (None) clears ``reviewed_at``: the usual limit applies.

    Used by "Still asleep: reopen" on the log's detail sheet, and meant for F2 ("she was
    still asleep then"). Refused (``SleepError``, 409) when a sleep is already running (this
    one or another: only one may be open) or a later sleep exists, since reopening it would
    overlap that one. The note and comments stay. The stats rows of the days the finished
    sleep touched are rebuilt: an open sleep isn't counted until it ends, exactly as after a
    fresh start. The row is read again under a row lock, so the checks see an edit the other
    parent saved meanwhile (as in ``discard_session``).

    Then the baby's sleep lock (``lock_baby_sleeps``, in its lock order: the sleep row
    first, then the baby), so a reopen and another save of the same baby run one after the
    other (#244). Without it, a sleep added by the other parent at the same moment could pass
    its overlap check before the reopen saved, and both commit: an open sleep with a later
    sleep after it. Now whichever comes second is refused by the usual rules (the reopen:
    "Only the most recent sleep can be reopened"; the add: ``overlaps_existing``).
    """
    session = lock_again(db, session)
    lock_baby_sleeps(db, session.baby_id)
    baby = db.get(Baby, session.baby_id)
    refusal = reopen_refusal(db, baby, session, still_asleep_at=still_asleep_at)
    if refusal is not None:
        raise SleepError(refusal)
    session.reviewed_at = still_asleep_at
    old = (session.start_at, session.end_at)
    session.end_at = None
    session.end_reason = None  # open again: it hasn't ended (#29)
    session.ended_by_id = None
    try:
        db.flush()
    except IntegrityError as e:  # the other parent pressed start at the same moment
        db.rollback()
        raise SleepError(ALREADY_SLEEPING) from e
    if baby is not None:
        refresh_for_change(db, baby, old)
    db.commit()
    db.refresh(session)
    return session


def discard_session(db: Session, session: SleepSession) -> None:
    """Delete a sleep logged by mistake: the toast's Undo after a SLEEP → WAKE UP double tap.

    Only the baby's most recent sleep, finished and shorter than ``MISTAP_MAX``, with no note
    and no comments (#76). Anything else is refused with ``SleepError`` (409): an open sleep of
    any age, a real sleep, or one with a note or comments, whose deletion needs the log's
    confirmation (#18).

    The row is read again under a row lock first, and every check runs on that fresh row in
    the same transaction. Otherwise, on Postgres, a comment, note or end time saved by someone
    else between the checks and the delete could be removed with it (the comments cascade):
    a comment insert needs a key-share lock on this row, so it waits, then fails on the
    foreign key once the row is gone. SQLite ignores FOR UPDATE but runs one writer at a time.

    Then the baby's sleep lock, before the checks (#299): the "most recent sleep" check sees
    a sleep the other parent added at the same moment, and the stats rebuild waits for them.
    """
    fresh = lock_again(db, session)
    lock_baby_sleeps(db, fresh.baby_id)
    if fresh.end_at is None:
        raise SleepError(STILL_OPEN)
    if fresh.notes or comment_counts(db, [fresh.id]).get(fresh.id, 0):
        raise SleepError(HAS_CONTENT)
    if has_later_sleep(db, fresh):
        raise SleepError(NOT_MOST_RECENT_UNDO)
    if fresh.end_at - fresh.start_at >= MISTAP_MAX:
        raise SleepError(TOO_LONG_TO_DISCARD)
    _delete_locked(db, fresh)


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


def whole_minutes(row: SleepSession) -> int | None:
    """The sleep's length in whole minutes, or None while it is open (#92).

    Rounded per sleep by ``Interval.minutes``, the same rule as the daily stats and the
    Excel "Daily totals" sheet, so a sleep day's rows add up to exactly its ``/stats`` totals
    (adding exact minutes and rounding the sum once can be 1-2 minutes off).
    """
    if row.end_at is None:
        return None
    return Interval(row.start_at, row.end_at).minutes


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
