"""Sleep endpoints, all scoped to one baby: /api/babies/{baby_id}/sleep/...

Parents (WriteAccess) can start/stop/add/edit/delete; the consultant (ReadAccess) can only
read, and only until their access ends.
"""

import uuid
from datetime import datetime

from fastapi import APIRouter, HTTPException, Query, status

from baby_sleep.deps import DB, ReadAccess, WriteAccess
from baby_sleep.models import SleepSession
from baby_sleep.schemas import (
    SleepManualCreate,
    SleepOut,
    SleepStart,
    SleepStatus,
    SleepStop,
    SleepUpdate,
)
from baby_sleep.services import sleep as svc

router = APIRouter(prefix="/api/babies/{baby_id}/sleep", tags=["sleep"])


def _conflict(e: svc.SleepError) -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e))


def _get_owned(db: DB, baby_id: uuid.UUID, sleep_id: uuid.UUID) -> SleepSession:
    s = db.get(SleepSession, sleep_id)
    if s is None or s.baby_id != baby_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sleep entry not found")
    return s


@router.get("/status")
def get_status(db: DB, access: ReadAccess) -> SleepStatus:
    current = svc.get_open_session(db, access.baby.id)
    last = svc.get_last_finished(db, access.baby.id)
    return SleepStatus(
        is_sleeping=current is not None,
        current=SleepOut.model_validate(current) if current else None,
        last_woke_at=last.end_at if last else None,
    )


@router.post("/start", status_code=status.HTTP_201_CREATED)
def start(db: DB, access: WriteAccess, body: SleepStart | None = None) -> SleepOut:
    body = body or SleepStart()
    try:
        s = svc.start_sleep(db, access.baby, access.user, at=body.at, notes=body.notes)
    except svc.SleepError as e:
        raise _conflict(e) from e
    return SleepOut.model_validate(s)


@router.post("/stop")
def stop(db: DB, access: WriteAccess, body: SleepStop | None = None) -> SleepOut:
    body = body or SleepStop()
    try:
        s = svc.stop_sleep(db, access.baby, access.user, at=body.at)
    except svc.SleepError as e:
        raise _conflict(e) from e
    return SleepOut.model_validate(s)


@router.post("", status_code=status.HTTP_201_CREATED)
def add_manual(db: DB, access: WriteAccess, body: SleepManualCreate) -> SleepOut:
    try:
        s = svc.add_manual(db, access.baby, access.user, body.start_at, body.end_at, body.notes)
    except svc.SleepError as e:
        raise _conflict(e) from e
    return SleepOut.model_validate(s)


@router.get("")
def list_log(
    db: DB,
    access: ReadAccess,
    since: datetime | None = Query(default=None),
    until: datetime | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=1000),
) -> list[SleepOut]:
    rows = svc.list_sessions(db, access.baby.id, since=since, until=until, limit=limit)
    counts = svc.comment_counts(db, [r.id for r in rows])
    out = []
    for r in rows:
        item = SleepOut.model_validate(r)
        item.comment_count = counts.get(r.id, 0)
        out.append(item)
    return out


@router.patch("/{sleep_id}")
def edit(db: DB, access: WriteAccess, sleep_id: uuid.UUID, body: SleepUpdate) -> SleepOut:
    s = _get_owned(db, access.baby.id, sleep_id)
    try:
        s = svc.update_session(db, s, body.start_at, body.end_at, body.notes)
    except svc.SleepError as e:
        raise _conflict(e) from e
    return SleepOut.model_validate(s)


@router.delete("/{sleep_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete(db: DB, access: WriteAccess, sleep_id: uuid.UUID) -> None:
    s = _get_owned(db, access.baby.id, sleep_id)
    db.delete(s)
    db.commit()
