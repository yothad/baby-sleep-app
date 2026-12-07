"""Sleep endpoints, all scoped to one baby: /api/babies/{baby_id}/sleep/...

Parents (WriteAccess) can start/stop/add/edit/delete/reopen/undo; the consultant
(ReadAccess) can only read, and only until their access ends. A consultant never changes
the log, not even through a read: only a parent's read closes an overdue sleep (#29).
"""

import uuid
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Query, Response, status

from baby_sleep.deps import DB, BabyAccess, ReadAccess, WriteAccess
from baby_sleep.models import Role, SleepSession
from baby_sleep.schemas import (
    AwareDatetime,
    SleepBulkCreate,
    SleepBulkOut,
    SleepLogOut,
    SleepManualCreate,
    SleepOut,
    SleepStart,
    SleepStatus,
    SleepStop,
    SleepUpdate,
)
from baby_sleep.services import auto_stop, sleep_bulk
from baby_sleep.services import sleep as svc
from baby_sleep.services.export import build_workbook

router = APIRouter(prefix="/api/babies/{baby_id}/sleep", tags=["sleep"])


def _conflict(e: svc.SleepError) -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e))


def _get_owned(db: DB, baby_id: uuid.UUID, sleep_id: uuid.UUID) -> SleepSession:
    s = db.get(SleepSession, sleep_id)
    if s is None or s.baby_id != baby_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sleep entry not found")
    return s


def _out_with_comments(db: DB, s: SleepSession) -> SleepOut:
    """The sleep with its real comment count, so the app knows right after a stop whether the
    toast may offer Undo (only a sleep with no note and no comments, #76)."""
    out = SleepOut.model_validate(s)
    out.comment_count = svc.comment_counts(db, [s.id]).get(s.id, 0)
    return out


def _close_overdue_for_parent(db: DB, access: BabyAccess) -> None:
    """Stop the baby's sleep if it is open past its limit (#29), when a parent is asking.
    A consultant never changes the log (Yotam on PR #157): for them it stays running."""
    if access.role == Role.PARENT:
        auto_stop.close_overdue(db, access.baby)


@router.get("/status")
def get_status(db: DB, access: ReadAccess) -> SleepStatus:
    """Asleep or awake right now. A sleep open past its age limit is stopped first when a
    parent asks (#29); a consultant sees it running, with its ``auto_stop_at``."""
    _close_overdue_for_parent(db, access)
    current = svc.get_open_session(db, access.baby.id)
    last = svc.get_last_finished(db, access.baby.id)
    return SleepStatus(
        is_sleeping=current is not None,
        current=SleepOut.model_validate(current) if current else None,
        last_woke_at=last.end_at if last else None,
        auto_stop_at=auto_stop.auto_stop_at(db, access.baby, current) if current else None,
    )


@router.post("/start", status_code=status.HTTP_201_CREATED)
def start(db: DB, access: WriteAccess, body: SleepStart | None = None) -> SleepOut:
    body = body or SleepStart()
    # A parent's write closes an overdue sleep too, so a consultant-only stretch can't keep
    # one running (#29); here it frees SLEEP after a forgotten WAKE UP.
    _close_overdue_for_parent(db, access)
    try:
        s = svc.start_sleep(db, access.baby, access.user, at=body.at, notes=body.notes)
    except svc.SleepError as e:
        raise _conflict(e) from e
    return _out_with_comments(db, s)


@router.post("/stop")
def stop(db: DB, access: WriteAccess, body: SleepStop | None = None) -> SleepOut:
    body = body or SleepStop()
    try:
        s = svc.stop_sleep(db, access.baby, access.user, at=body.at, tags=body.tag_changes())
    except svc.SleepError as e:
        raise _conflict(e) from e
    return _out_with_comments(db, s)


@router.post("", status_code=status.HTTP_201_CREATED)
def add_manual(db: DB, access: WriteAccess, body: SleepManualCreate) -> SleepOut:
    _close_overdue_for_parent(db, access)  # as for start (#29)
    try:
        s = svc.add_manual(
            db,
            access.baby,
            access.user,
            body.start_at,
            body.end_at,
            body.notes,
            tags=body.tag_changes(),
        )
    except svc.SleepError as e:
        raise _conflict(e) from e
    return SleepOut.model_validate(s)


@router.post(
    "/bulk",
    status_code=status.HTTP_201_CREATED,
    responses={422: {"description": "Nothing saved; `detail` lists each row's problems"}},
)
def add_bulk(db: DB, access: WriteAccess, body: SleepBulkCreate) -> SleepBulkOut:
    """Add several finished sleeps at once, all or nothing (#38, the "Add several" screen).

    201 with what happened to each row: "added", or "duplicate" (the same start and end as a
    sleep already in the log: skipped, so sending the same rows twice is harmless). 422 when
    any row has a problem: nothing is saved, and ``detail`` lists every problem by row
    (``SleepBulkProblem``). Parents only.
    """
    _close_overdue_for_parent(db, access)  # as for start (#29)
    try:
        return sleep_bulk.add_bulk(db, access.baby, access.user, body.rows)
    except sleep_bulk.BulkRowsInvalid as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=[p.model_dump() for p in e.problems],
        ) from e


@router.get("")
def list_log(
    db: DB,
    access: ReadAccess,
    # AwareDatetime, like the body models: a naive time is refused with 422 instead of
    # reaching the database column and failing there with a 500 (#13).
    since: AwareDatetime | None = Query(default=None),
    until: AwareDatetime | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=1000),
) -> list[SleepLogOut]:
    """The log, newest first. Each sleep says which sleep day it belongs to and whether it
    is night or a nap (#14), so the app groups by sleep day, never by calendar date. A
    sleep open past its age limit is stopped first when a parent asks (#29)."""
    _close_overdue_for_parent(db, access)
    rows = svc.list_sessions(db, access.baby.id, since=since, until=until, limit=limit)
    counts = svc.comment_counts(db, [r.id for r in rows])
    labels = svc.sleep_labels(db, access.baby, rows)
    return [
        SleepLogOut.model_validate(
            {
                **SleepOut.model_validate(r).model_dump(),
                "comment_count": counts.get(r.id, 0),
                "sleep_day": labels[r.id].sleep_day,
                "night": labels[r.id].night,
            }
        )
        for r in rows
    ]


@router.get("/export.xlsx", response_class=Response)
def export_excel(db: DB, access: ReadAccess) -> Response:
    """The whole log as an Excel file (parents, and consultants while their access lasts)."""
    data = build_workbook(db, access.baby)
    safe = "".join(ch for ch in access.baby.name if ch.isalnum() or ch in " -_").strip() or "baby"
    today = datetime.now(UTC).astimezone(ZoneInfo(access.baby.timezone)).date().isoformat()
    filename = f"{safe.replace(' ', '-')}-sleep-log-{today}.xlsx"
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.patch("/{sleep_id}")
def edit(db: DB, access: WriteAccess, sleep_id: uuid.UUID, body: SleepUpdate) -> SleepOut:
    s = _get_owned(db, access.baby.id, sleep_id)
    try:
        s = svc.update_session(
            db, s, body.start_at, body.end_at, body.notes, tags=body.tag_changes()
        )
    except svc.SleepError as e:
        raise _conflict(e) from e
    return SleepOut.model_validate(s)


@router.delete("/{sleep_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete(db: DB, access: WriteAccess, sleep_id: uuid.UUID) -> None:
    s = _get_owned(db, access.baby.id, sleep_id)
    svc.delete_session(db, s)


@router.post("/{sleep_id}/reopen")
def reopen(db: DB, access: WriteAccess, sleep_id: uuid.UUID) -> SleepOut:
    """The baby is still asleep: clear the end time of the most recent sleep (#18, F2).
    409 if a sleep is already running or a later sleep exists."""
    s = _get_owned(db, access.baby.id, sleep_id)
    try:
        s = svc.reopen_session(db, s)
    except svc.SleepError as e:
        raise _conflict(e) from e
    return _out_with_comments(db, s)


@router.post("/{sleep_id}/discard", status_code=status.HTTP_204_NO_CONTENT)
def discard(db: DB, access: WriteAccess, sleep_id: uuid.UUID) -> None:
    """Undo a mistaken SLEEP → WAKE UP double tap: delete the most recent sleep if it is
    finished, under a minute long, and has no note and no comments (#76). 409 otherwise."""
    s = _get_owned(db, access.baby.id, sleep_id)
    try:
        svc.discard_session(db, s)
    except svc.SleepError as e:
        raise _conflict(e) from e
