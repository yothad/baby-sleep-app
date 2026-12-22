"""Add several finished sleeps at once: the "Add several" screen (#38, slice 1).

The batch is saved **all or nothing**. Every row is checked first, and if any has a
problem nothing is written and every problem is returned, with its row, so the parent can
fix them all in one go:

* a time without a timezone offset (it can't be placed on any clock);
* a wake-up that isn't after the start (but see below: a row that starts and wakes up at
  the same moment may be a duplicate);
* a start or wake-up later than now (the same rule as the big button and manual add, #11);
* an overlap with a sleep already in the log, the one still running included;
* an overlap with another row of the same batch (both rows are marked).

A row with the same start and end as a sleep already in the log, **to the minute**, is a
**duplicate**: it is skipped, not refused, and the sleep in the log is left as it is (its note
is not overwritten). So sending the same rows twice, or a file that overlaps what was already
typed in (slice 2, the upload), is harmless. To the minute, because a sleep logged with the
big button carries seconds (20:00:37) that neither the form nor a file shows: the export
writes hh:mm, so an exported file uploaded back must still match (review of #153). For the
same reason a row that starts and wakes up at the same moment (10:00 - 10:00) is a duplicate
when it matches a logged sleep shorter than a minute, and a problem when it matches nothing
(#237).

``check_rows`` does the checks and ``save_rows`` the saving, so the upload
(``services.sleep_import``) can show a preview from the same checks before saving.

The rows are saved as ``source = manual``, like the single "Add sleep" sheet, and the stats
of every day they touch are rebuilt **once**, in the same transaction (CLAUDE.md rule 9).
"""

import uuid
from bisect import bisect_left
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from baby_sleep.models import Baby, EndReason, SleepSession, SleepSource, User
from baby_sleep.schemas import (
    NAIVE_TIME,
    SleepBulkOut,
    SleepBulkProblem,
    SleepBulkRow,
    SleepBulkRowResult,
)
from baby_sleep.services.sleep import (
    END_IN_FUTURE,
    OVERLAPS,
    START_IN_FUTURE,
    WAKE_BEFORE_START,
    SleepRefusalCode,
    lock_baby_sleeps,
)
from baby_sleep.sleepstats.store import refresh_for_change

OVERLAPS_ROW = "Overlaps row {n} of this batch"


class BulkRowsInvalid(Exception):
    """The batch was refused: nothing was saved. ``problems`` lists each one, by row."""

    def __init__(self, problems: list[SleepBulkProblem]) -> None:
        super().__init__(f"{len(problems)} problem(s) in the rows")
        self.problems = problems


@dataclass(frozen=True)
class _Span:
    """A row whose own times are fine, as UTC instants, waiting for the overlap checks."""

    index: int
    start: datetime
    end: datetime


# The codes ``_problem`` can give: Add / Edit's four, and the two only a batch can have.
BulkCheckCode = Literal[SleepRefusalCode, "naive_time", "overlaps_row"]


def _problem(
    index: int, field: str, kind: BulkCheckCode, msg: str, other: int | None = None
) -> SleepBulkProblem:
    """One problem of row ``index``, on ``field`` ("start_at" or "end_at"), in the shape of
    FastAPI's own validation errors. ``kind`` is the code the app translates, ``msg`` the
    English text; ``other`` is the other row of an overlap inside the batch."""
    return SleepBulkProblem.model_validate(
        {
            "loc": ["body", "rows", index, field],
            "type": kind,
            "msg": msg,
            "ctx": None if other is None else {"other_row": other},
        }
    )


def _is_aware(dt: datetime) -> bool:
    """Whether ``dt`` carries a timezone offset: the same test as the API's ``AwareDatetime``
    (``schemas.require_tz``), asked here instead of raised, so it can be listed per row.

    Only the offset, not ``require_tz`` itself: that also refuses a time that overflows UTC,
    which isn't a missing offset (``SleepBulkRow`` already refuses those, ``schemas.fits_utc``).
    """
    return dt.tzinfo is not None and dt.utcoffset() is not None


def _own_problems(index: int, row: SleepBulkRow, now: datetime) -> list[SleepBulkProblem]:
    """Problems a row has on its own, without looking at any other sleep."""
    naive = [f for f in ("start_at", "end_at") if not _is_aware(getattr(row, f))]
    if naive:
        # Without an offset, the order and the future can't be judged either.
        return [_problem(index, f, "naive_time", NAIVE_TIME) for f in naive]
    out = []
    if row.end_at <= row.start_at:
        out.append(_problem(index, "end_at", "end_before_start", WAKE_BEFORE_START))
    if row.start_at > now:
        out.append(_problem(index, "start_at", "start_in_future", START_IN_FUTURE))
    if row.end_at > now:
        out.append(_problem(index, "end_at", "end_in_future", END_IN_FUTURE))
    return out


def _only_zero_length(row: SleepBulkRow, own: list[SleepBulkProblem]) -> bool:
    """Whether the row's one problem is that it wakes up at the very moment it starts: such a
    row may still be a duplicate of a logged sleep shorter than a minute (#237). A wake-up
    truly before the start is never one."""
    return [p.type for p in own] == ["end_before_start"] and row.end_at == row.start_at


def _logged_sleeps(db: Session, baby_id: uuid.UUID, spans: list[_Span]) -> list[SleepSession]:
    """The baby's sleeps that could clash with any row: one query for the whole batch,
    over the time from the earliest start to the latest wake-up (a running sleep has no
    end yet, so it clashes with anything after its start).

    The bounds are inclusive on purpose: sleeps that only touch the batch are fetched too,
    and ``_LogOverlaps`` decides that touching is allowed (one wakes at 10:00, the next
    starts at 10:00), as in ``services.sleep``.

    The window covers the whole minute at both ends: a duplicate matches to the minute, so
    a row 10:00 - 10:00 must find a sleep logged 10:00:05 - 10:00:25, and an Excel row
    10:00:06 - 10:00:06 (rounded up) a sleep logged 10:00:05.7 - 10:00:05.8 (#237)."""
    earliest = to_the_minute(min(s.start for s in spans))
    latest = a_minute_after(to_the_minute(max(s.end for s in spans)))
    return logged_between(db, baby_id, earliest, latest)


def _batch_overlaps(spans: list[_Span]) -> list[SleepBulkProblem]:
    """Rows of the batch that overlap another row. Each such row is told once, naming one row
    it overlaps; for a pair, both rows name each other.

    Linear after sorting by start, whatever the rows (a file may have 2,000 lines, and 2,000
    copies of one line made every pair a problem: seconds and gigabytes, review of #182):

    * forward, a row that starts before the latest wake-up so far overlaps the row that
      wakes up then;
    * a row no earlier row overlaps, but that ends after the next row starts, overlaps that
      next row (sorted by start, the next row is the one that starts soonest after it).
    """
    ordered = sorted(spans, key=lambda s: (s.start, s.index))
    other: dict[int, _Span] = {}  # row index -> the one row it is told it overlaps
    latest: _Span | None = None  # of the rows so far, the one that wakes up last
    for row in ordered:
        if latest is not None and latest.end > row.start:
            other[row.index] = latest
        if latest is None or row.end > latest.end:
            latest = row
    for a, b in pairwise(ordered):
        if a.index not in other and b.start < a.end:
            other[a.index] = b
    return [_problem(i, "start_at", "overlaps_row", _row_msg(o), o.index) for i, o in other.items()]


def _row_msg(other: _Span) -> str:
    return OVERLAPS_ROW.format(n=other.index + 1)  # people count rows from 1


def to_the_minute(dt: datetime) -> datetime:
    """``dt`` in UTC, without its seconds."""
    return dt.astimezone(UTC).replace(second=0, microsecond=0)


def a_minute_after(dt: datetime) -> datetime:
    """``dt`` plus a minute, or the last moment a datetime can hold if there is no minute
    after it (9999-12-31 23:59 UTC): the end of a search window must never overflow into a
    500 (QA on #417)."""
    last = datetime.max.replace(tzinfo=UTC)
    return last if dt.astimezone(UTC) > last - timedelta(minutes=1) else dt + timedelta(minutes=1)


def minute_key(start: datetime, end: datetime) -> tuple[datetime, datetime]:
    """The one duplicate rule (see the module docstring): two sleeps are the same when this
    key is, the start and the wake-up in UTC, to the minute. The form and the upload both
    look rows up by it."""
    return to_the_minute(start), to_the_minute(end)


def logged_by_minute(logged: list[SleepSession]) -> dict[tuple[datetime, datetime], uuid.UUID]:
    """The finished sleeps of ``logged`` by ``minute_key``, to look a row up in one step (a
    running sleep, with no end, is never a duplicate of a finished row)."""
    return {minute_key(s.start_at, s.end_at): s.id for s in logged if s.end_at is not None}


def logged_between(
    db: Session, baby_id: uuid.UUID, lo: datetime, hi: datetime
) -> list[SleepSession]:
    """The baby's sleeps that start before ``hi`` and are still running or end after ``lo``
    (inclusive bounds; see ``_logged_sleeps``)."""
    return list(
        db.scalars(
            select(SleepSession).where(
                SleepSession.baby_id == baby_id,
                SleepSession.start_at <= hi,
                SleepSession.end_at.is_(None) | (SleepSession.end_at >= lo),
            )
        )
    )


class _LogOverlaps:
    """Whether a time span overlaps any logged sleep, in O(log n) a span: the sleeps sorted by
    start, with the latest wake-up among each prefix (a running sleep wakes up never). A span
    overlaps the log when some sleep that starts before the span ends wakes up after it
    starts, which is that prefix's latest wake-up. Exact even if logged sleeps overlapped."""

    def __init__(self, logged: list[SleepSession]) -> None:
        ordered = sorted(logged, key=lambda s: s.start_at)
        self.starts = [s.start_at for s in ordered]
        self.latest_end: list[datetime | None] = []  # None: one of them is still running
        latest: datetime | None = None
        for i, s in enumerate(ordered):
            if s.end_at is None or (i and self.latest_end[-1] is None):
                self.latest_end.append(None)
                continue
            latest = s.end_at if latest is None else max(latest, s.end_at)
            self.latest_end.append(latest)

    def hit(self, start: datetime, end: datetime) -> bool:
        k = bisect_left(self.starts, end)  # sleeps [0, k) start before the span ends
        if k == 0:
            return False
        latest = self.latest_end[k - 1]
        return latest is None or latest > start  # touching (== start) is no overlap


@dataclass(frozen=True)
class BulkMatch:
    """The outcome of ``match_rows``: the rows' own problems, the rows that are duplicates
    (row index → the logged sleep they match), the rows that would be added, and the log
    they were matched against (for ``check_overlaps``)."""

    problems: list[SleepBulkProblem]
    duplicates: dict[int, uuid.UUID]
    new: list[_Span]
    logged: list[SleepSession]


@dataclass(frozen=True)
class BulkCheck:
    """The outcome of ``check_rows``: every problem (sorted by row), the rows that are
    duplicates (row index → the logged sleep they match), and the rows to add."""

    problems: list[SleepBulkProblem]
    duplicates: dict[int, uuid.UUID]
    new: list[_Span]


def match_rows(
    db: Session, baby_id: uuid.UUID, rows: list[SleepBulkRow], now: datetime
) -> BulkMatch:
    """The first half of ``check_rows``: each row on its own, and which rows are already in
    the log. One query and one look-up a row, so the upload can count the new rows (and
    refuse too many) before the overlap checks."""
    problems: list[SleepBulkProblem] = []
    spans: list[_Span] = []
    instants: list[_Span] = []  # rows that start and wake up at the same moment
    for i, row in enumerate(rows):
        own = _own_problems(i, row, now)
        span = _Span(i, row.start_at.astimezone(UTC), row.end_at.astimezone(UTC))
        if _only_zero_length(row, own):
            instants.append(span)
        else:
            problems += own
            if not own:
                spans.append(span)

    logged = _logged_sleeps(db, baby_id, spans + instants) if spans or instants else []
    by_minute = logged_by_minute(logged)
    duplicates: dict[int, uuid.UUID] = {}
    new: list[_Span] = []
    for span in spans:
        same = by_minute.get(minute_key(span.start, span.end))
        if same is not None:
            duplicates[span.index] = same
        else:
            new.append(span)
    # A sleep shorter than a minute is exported as 10:00 - 10:00 (the CSV writes whole
    # minutes; Excel writes whole seconds, so under a second there): that line is the logged
    # sleep, a duplicate. Matching nothing, it is still a wake-up not after the start (#237).
    for span in instants:
        same = by_minute.get(minute_key(span.start, span.end))
        if same is not None:
            duplicates[span.index] = same
        else:
            problems.append(_problem(span.index, "end_at", "end_before_start", WAKE_BEFORE_START))
    return BulkMatch(problems, duplicates, new, logged)


def check_overlaps(match: BulkMatch) -> BulkCheck:
    """The second half of ``check_rows``: the new rows against the log and each other."""
    problems = list(match.problems)
    log = _LogOverlaps(match.logged)
    problems += [
        _problem(span.index, "start_at", "overlaps_existing", OVERLAPS)
        for span in match.new
        if log.hit(span.start, span.end)
    ]
    # Every row that would be added, also one that overlaps the log: a row that clashes with
    # it is told now, not after the first one is fixed.
    problems += _batch_overlaps(match.new)
    # By row, and within a row the start before the wake-up (the order the screen shows).
    problems.sort(key=lambda p: (int(p.loc[2]), p.loc[3] != "start_at"))
    return BulkCheck(problems, match.duplicates, match.new)


def check_rows(
    db: Session, baby_id: uuid.UUID, rows: list[SleepBulkRow], now: datetime
) -> BulkCheck:
    """Check every row on its own, against the log and against each other. Writes nothing."""
    return check_overlaps(match_rows(db, baby_id, rows, now))


def save_rows(
    db: Session, baby: Baby, user: User, rows: list[SleepBulkRow], check: BulkCheck
) -> dict[int, SleepSession]:
    """Save the new rows of a batch ``check_rows`` found no problem in, and rebuild the stats,
    in one transaction. Returns the new sleeps by row index."""
    if check.problems:  # a caller's mistake: never save part of a refused batch
        raise BulkRowsInvalid(check.problems)
    new = check.new
    sleeps = {
        span.index: SleepSession(
            baby_id=baby.id,
            start_at=span.start,
            end_at=span.end,
            source=SleepSource.MANUAL,
            end_reason=EndReason.MANUAL,  # typed in (#29)
            notes=rows[span.index].notes,
            fell_asleep_where=rows[span.index].fell_asleep_where,
            fell_asleep_how=rows[span.index].fell_asleep_how,
            created_by_id=user.id,
        )
        for span in new
    }
    db.add_all(sleeps.values())
    db.flush()  # gives each new sleep its id
    if new:
        # Once for the whole batch: the days from the earliest new sleep to the latest.
        refresh_for_change(db, baby, *((s.start, s.end) for s in new))
    db.commit()
    return sleeps


def add_bulk(
    db: Session, baby: Baby, user: User, rows: list[SleepBulkRow], now: datetime | None = None
) -> SleepBulkOut:
    """Check every row, then save the new ones in one transaction, or nothing.

    Returns what happened to each row ("added" or "duplicate"). Raises ``BulkRowsInvalid``
    with every problem when any row has one; the database is then unchanged.

    The baby's sleep lock is taken before the rows are checked against the log, so the
    same rows sent twice at the same moment are saved once (#155).
    """
    lock_baby_sleeps(db, baby.id)
    check = check_rows(db, baby.id, rows, now or datetime.now(UTC))
    if check.problems:
        raise BulkRowsInvalid(check.problems)
    sleeps = save_rows(db, baby, user, rows, check)
    duplicates = check.duplicates
    results = [
        SleepBulkRowResult(index=i, status="added", sleep_id=s.id) for i, s in sleeps.items()
    ] + [
        SleepBulkRowResult(index=i, status="duplicate", sleep_id=sid)
        for i, sid in duplicates.items()
    ]
    results.sort(key=lambda r: r.index)
    return SleepBulkOut(added=len(sleeps), skipped=len(duplicates), rows=results)
