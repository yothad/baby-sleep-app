"""Add several finished sleeps at once: the "Add several" screen (#38, slice 1).

The batch is saved **all or nothing**. Every row is checked first, and if any has a
problem nothing is written and every problem is returned, with its row, so the parent can
fix them all in one go:

* a time without a timezone offset (it can't be placed on any clock);
* a wake-up that isn't after the start;
* a start or wake-up later than now (the same rule as the big button and manual add, #11);
* an overlap with a sleep already in the log, the one still running included;
* an overlap with another row of the same batch (both rows are marked).

A row with the same start and end as a sleep already in the log, **to the minute**, is a
**duplicate**: it is skipped, not refused, and the sleep in the log is left as it is (its note
is not overwritten). So sending the same rows twice, or a file that overlaps what was already
typed in (slice 2, the upload), is harmless. To the minute, because a sleep logged with the
big button carries seconds (20:00:37) that neither the form nor a file shows: the export
writes hh:mm, so an exported file uploaded back must still match (review of #153).

``check_rows`` does the checks and ``save_rows`` the saving, so the upload
(``services.sleep_import``) can show a preview from the same checks before saving.

The rows are saved as ``source = manual``, like the single "Add sleep" sheet, and the stats
of every day they touch are rebuilt **once**, in the same transaction (CLAUDE.md rule 9).
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from baby_sleep.models import Baby, EndReason, SleepSession, SleepSource, User
from baby_sleep.schemas import (
    NAIVE_TIME,
    SleepBulkOut,
    SleepBulkProblem,
    SleepBulkRow,
    SleepBulkRowResult,
    require_tz,
)
from baby_sleep.services.sleep import END_IN_FUTURE, OVERLAPS, START_IN_FUTURE, WAKE_BEFORE_START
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


def _problem(
    index: int, field: str, kind: str, msg: str, other: int | None = None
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
    """Whether ``dt`` carries a timezone offset: the same check as the API's ``AwareDatetime``
    (``schemas.require_tz``), asked here instead of raised, so it can be listed per row."""
    try:
        require_tz(dt)
    except ValueError:
        return False
    return True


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


def _logged_sleeps(db: Session, baby_id: uuid.UUID, spans: list[_Span]) -> list[SleepSession]:
    """The baby's sleeps that could clash with any row: one query for the whole batch,
    over the time from the earliest start to the latest wake-up (a running sleep has no
    end yet, so it clashes with anything after its start).

    The bounds are inclusive on purpose: sleeps that only touch the batch are fetched too,
    and ``_overlaps`` alone decides that touching is allowed (one place for that rule)."""
    return logged_between(db, baby_id, min(s.start for s in spans), max(s.end for s in spans))


def _overlaps(
    a_start: datetime, a_end: datetime | None, b_start: datetime, b_end: datetime
) -> bool:
    """Whether two sleeps share time. Touching (one wakes at 10:00, the next starts at 10:00)
    is not overlapping, as in ``services.sleep``. ``a_end`` None = still running."""
    return a_start < b_end and (a_end is None or a_end > b_start)


def _batch_overlaps(spans: list[_Span]) -> list[SleepBulkProblem]:
    """Rows of the batch that overlap each other; both rows of each pair are marked.

    Sorted by start, a row can only overlap the rows after it that start before it ends,
    so the inner loop stops early (a batch is at most ``BULK_MAX_ROWS`` rows anyway).
    """
    out = []
    ordered = sorted(spans, key=lambda s: (s.start, s.index))
    for i, a in enumerate(ordered):
        for b in ordered[i + 1 :]:
            if b.start >= a.end:
                break
            out.append(_problem(a.index, "start_at", "overlaps_row", _row_msg(b), b.index))
            out.append(_problem(b.index, "start_at", "overlaps_row", _row_msg(a), a.index))
    return out


def _row_msg(other: _Span) -> str:
    return OVERLAPS_ROW.format(n=other.index + 1)  # people count rows from 1


def _to_the_minute(dt: datetime) -> datetime:
    return dt.replace(second=0, microsecond=0)


def same_to_the_minute(logged: SleepSession, start: datetime, end: datetime) -> bool:
    """Whether ``start`` to ``end`` is ``logged`` again: the same start and end, to the minute
    (see the module docstring). The one duplicate rule: the upload uses it too. A running
    sleep (no end) is never a duplicate of a finished row."""
    if logged.end_at is None:
        return False
    return (_to_the_minute(logged.start_at), _to_the_minute(logged.end_at)) == (
        _to_the_minute(start.astimezone(UTC)),
        _to_the_minute(end.astimezone(UTC)),
    )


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


@dataclass(frozen=True)
class BulkCheck:
    """The outcome of ``check_rows``: every problem (sorted by row), the rows that are
    duplicates (row index → the logged sleep they match), and the rows to add."""

    problems: list[SleepBulkProblem]
    duplicates: dict[int, uuid.UUID]
    new: list[_Span]


def check_rows(
    db: Session, baby_id: uuid.UUID, rows: list[SleepBulkRow], now: datetime
) -> BulkCheck:
    """Check every row on its own, against the log and against each other. Writes nothing."""
    problems: list[SleepBulkProblem] = []
    spans: list[_Span] = []
    for i, row in enumerate(rows):
        own = _own_problems(i, row, now)
        problems += own
        if not own:
            spans.append(_Span(i, row.start_at.astimezone(UTC), row.end_at.astimezone(UTC)))

    logged = _logged_sleeps(db, baby_id, spans) if spans else []
    duplicates: dict[int, uuid.UUID] = {}
    new: list[_Span] = []
    for span in spans:
        same = next((s for s in logged if same_to_the_minute(s, span.start, span.end)), None)
        if same is not None:
            duplicates[span.index] = same.id
            continue
        if any(_overlaps(s.start_at, s.end_at, span.start, span.end) for s in logged):
            problems.append(_problem(span.index, "start_at", "overlaps_existing", OVERLAPS))
        new.append(span)
    # Every row that would be added, also one that overlaps the log: a row that clashes with
    # it is told now, not after the first one is fixed.
    problems += _batch_overlaps(new)
    # By row, and within a row the start before the wake-up (the order the screen shows).
    problems.sort(key=lambda p: (int(p.loc[2]), p.loc[3] != "start_at"))
    return BulkCheck(problems, duplicates, new)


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
    """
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
