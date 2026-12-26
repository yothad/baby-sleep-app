"""Sleep endpoints, all scoped to one baby: /api/babies/{baby_id}/sleep/...

Parents (WriteAccess) can start/stop/add/edit/delete/reopen/undo; the consultant
(ReadAccess) can only read, and only until their access ends. A consultant never changes
the log, not even through a read: only a parent's read closes an overdue sleep (#29). The
consultant is shown it as the parents will see it, ending at its automatic stop (#176).
"""

import re
import unicodedata
import uuid
from collections.abc import Callable, Coroutine
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

from fastapi import APIRouter, File, HTTPException, Query, Request, Response, UploadFile, status
from fastapi.routing import APIRoute

from baby_sleep import tuning
from baby_sleep.deps import DB, BabyAccess, ReadAccess, WriteAccess
from baby_sleep.models import Baby, Role, SleepSession
from baby_sleep.schemas import (
    AwareDatetime,
    SleepBulkCreate,
    SleepBulkOut,
    SleepImportFileProblem,
    SleepImportOut,
    SleepLogOut,
    SleepManualCreate,
    SleepOut,
    SleepStart,
    SleepStatus,
    SleepStop,
    SleepUpdate,
)
from baby_sleep.services import auto_stop, export, sleep_bulk, sleep_import
from baby_sleep.services import sleep as svc

router = APIRouter(prefix="/api/babies/{baby_id}/sleep", tags=["sleep"])


class SleepConflict(HTTPException):
    """A refused sleep change as a 409. ``main.refused_with_code`` answers it with a
    ``RefusalOut``: the English ``detail`` as before, plus the error's ``code`` (#112)."""

    def __init__(self, error: svc.SleepError) -> None:
        super().__init__(status_code=status.HTTP_409_CONFLICT, detail=str(error))
        self.code = error.code


def _conflict(e: svc.SleepError) -> SleepConflict:
    return SleepConflict(e)


def rows_invalid(e: sleep_bulk.BulkRowsInvalid) -> HTTPException:
    """A refused batch of rows ("Add several" or a file import) as a 422 whose ``detail`` lists
    every problem by row (``SleepBulkProblem``). #129: both endpoints wrote it out."""
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail=[p.model_dump() for p in e.problems],
    )


def _get_owned(db: DB, baby_id: uuid.UUID, sleep_id: uuid.UUID) -> SleepSession:
    """The sleep ``sleep_id`` when it is this baby's; else 404 "Sleep entry not found", the
    same for a missing sleep and another baby's one, so nobody learns that another family's
    sleep exists. One check for every router that takes a sleep's id (#129). The other
    routers import it under this name: tests/test_auto_stop.py replaces it by name."""
    s = db.get(SleepSession, sleep_id)
    if s is None or s.baby_id != baby_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sleep entry not found")
    return s


def file_refused(problem: SleepImportFileProblem) -> HTTPException:
    """A whole uploaded file refused (too big, unreadable, ...) as a 422 whose ``detail`` is
    a list of that one problem, ``loc`` = ``["file"]``."""
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=[problem.model_dump()]
    )


class ImportSizeLimitRoute(APIRoute):
    """The upload route, refusing a request whose ``Content-Length`` is already too big
    before its body is received (#247).

    FastAPI receives and stores the whole multipart body before the route function and its
    dependencies run (checked on FastAPI 0.162), so neither can stop a big upload early.
    This route class checks the header first, and only then hands over to FastAPI's usual
    handling. It answers with the same 422 "too big" as the check after reading, so the phone
    shows the same message. It comes before the access check: anyone may get "too big", which
    says nothing about the baby."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        """FastAPI's handler for this route, with the size check in front."""
        handler = super().get_route_handler()

        async def check_size_first(request: Request) -> Response:
            if sleep_import.declared_too_big(request.headers.get("content-length")):
                raise file_refused(
                    sleep_import.ImportFileError("too_big", sleep_import.TOO_BIG).problem
                )
            return await handler(request)

        return check_size_first


def _out_with_comments(db: DB, s: SleepSession) -> SleepOut:
    """The sleep with its real comment count, so the app knows right after a stop whether the
    toast may offer Undo (only a sleep with no note and no comments, #76)."""
    out = SleepOut.model_validate(s)
    out.comment_count = svc.comment_counts(db, [s.id]).get(s.id, 0)
    return out


def _close_overdue_for_parent(db: DB, access: BabyAccess) -> None:
    """Stop the baby's sleep if it is open past its limit (#29), when a parent is asking.
    A consultant never changes the log (Yotam on PR #157): it stays open in the database,
    and they are shown it stopped (``_as_shown``, #176)."""
    if access.role == Role.PARENT:
        auto_stop.close_overdue(db, access.baby)


def _as_shown(db: DB, access: BabyAccess, rows: list[SleepSession]) -> list[SleepSession]:
    """The sleeps as this reader is shown them. A parent's read has already closed an
    overdue sleep (``_close_overdue_for_parent``); a consultant's never does, so they are
    shown it as the parents will see it, ending at its automatic stop, unsaved (#176)."""
    if access.role == Role.PARENT:
        return rows
    return auto_stop.shown_as_auto_stopped(db, access.baby, rows)


@router.get("/status")
def get_status(db: DB, access: ReadAccess) -> SleepStatus:
    """Asleep or awake right now. A sleep open past its age limit is stopped first when a
    parent asks (#29); a consultant is shown it already stopped, though nothing is saved
    (#176). Within its limit, the sleep comes with its ``auto_stop_at``."""
    seen = auto_stop.open_sleep_now(db, access.baby, may_stop=access.role == Role.PARENT)
    last_woke_at = seen.shown_stopped_at
    if last_woke_at is None:
        last = svc.get_last_finished(db, access.baby.id)
        last_woke_at = last.end_at if last else None
    return SleepStatus(
        is_sleeping=seen.running is not None,
        current=SleepOut.model_validate(seen.running) if seen.running else None,
        last_woke_at=last_woke_at,
        auto_stop_at=seen.stops_at,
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
        s = svc.stop_sleep(
            db,
            access.baby,
            access.user,
            at=body.at,
            tags=body.tag_changes(),
            at_limit=body.at_limit,
            sleep_id=body.sleep_id,
        )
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
    sleep already in the log, to the minute: skipped, so sending the same rows twice is
    harmless). 422 when any row has a problem: nothing is saved, and ``detail`` lists every
    problem by row (``SleepBulkProblem``). Parents only.
    """
    _close_overdue_for_parent(db, access)  # as for start (#29)
    try:
        return sleep_bulk.add_bulk(db, access.baby, access.user, body.rows)
    except sleep_bulk.BulkRowsInvalid as e:
        raise rows_invalid(e) from e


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
    sleep open past its age limit is stopped first when a parent asks (#29), and shown
    stopped to a consultant (#176)."""
    _close_overdue_for_parent(db, access)
    rows = svc.list_sessions(db, access.baby.id, since=since, until=until, limit=limit)
    rows = _as_shown(db, access, rows)
    counts = svc.comment_counts(db, [r.id for r in rows])
    labels = svc.sleep_labels(db, access.baby, rows)
    reopenable = _reopenable(db, access, rows)
    return [
        SleepLogOut.model_validate(
            {
                **SleepOut.model_validate(r).model_dump(),
                "comment_count": counts.get(r.id, 0),
                "sleep_day": labels[r.id].sleep_day,
                "night": labels[r.id].night,
                "can_reopen": r.id == reopenable,
                "whole_minutes": svc.whole_minutes(r),
            }
        )
        for r in rows
    ]


def _reopenable(db: DB, access: BabyAccess, rows: list[SleepSession]) -> uuid.UUID | None:
    """The id of the log row "Still asleep: reopen" may be offered on, or None (#175).

    Only the first row can qualify: the log is newest first, so every other row has a later
    sleep. It is checked with ``reopen_refusal``, the reopen endpoint's own rule, so the app
    shows the button exactly when the reopen would be accepted. Parents only, like the
    endpoint (a consultant never writes)."""
    if access.role != Role.PARENT or not rows:
        return None
    newest = rows[0]
    return newest.id if svc.reopen_refusal(db, access.baby, newest) is None else None


XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
CSV_TYPE = "text/csv; charset=utf-8"


def _ascii_file_name(filename: str) -> str:
    """``filename`` with only ASCII letters, digits, ``.``, ``-`` and ``_`` left: "Zoë-…" gives
    "Zoe-…" (accents dropped), "נועה-sleep-log-….xlsx" gives "sleep-log-….xlsx" (the dashes
    left by the removed letters are tidied up). Anything else, quotes and line breaks
    included, is removed, so the result is always safe inside ``filename="…"``."""
    # NFKD splits "ë" into "e" + a combining mark, which the filter below then drops.
    plain = unicodedata.normalize("NFKD", filename)
    plain = re.sub(r"[^A-Za-z0-9._-]", "", plain)
    plain = re.sub(r"-{2,}", "-", plain).lstrip("-._")
    return plain or "download"


def content_disposition(filename: str) -> str:
    """The ``Content-Disposition`` header that saves the file as ``filename`` (#61).

    HTTP headers must be Latin-1, so a Hebrew (or Arabic, Cyrillic, emoji) name can't go in
    ``filename="…"`` as it is: Starlette fails with a 500. RFC 6266 / RFC 5987: an ASCII
    ``filename="…"`` for old clients, plus ``filename*=UTF-8''<percent-encoded name>``, which
    browsers and the phone app (``downloadName()`` in app.js) prefer. ``filename*`` is only
    added when ``_ascii_file_name`` changes the name: a non-ASCII name, and also an ASCII
    one it tidies (a space, "--", a leading ``_``: "Mary - Ann"), which then gets both forms.
    """
    fallback = _ascii_file_name(filename)
    header = f'attachment; filename="{fallback}"'
    if fallback != filename:
        # quote(safe="") percent-encodes everything except letters, digits and "_.-~", all
        # allowed bare in RFC 5987, so quotes, ";" and line breaks can't break the header.
        header += f"; filename*=UTF-8''{quote(filename, safe='')}"
    return header


def _download(content: bytes, media_type: str, filename: str) -> Response:
    """A file the browser saves, never kept in a cache (it holds the family's log)."""
    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Content-Disposition": content_disposition(filename),
            "Cache-Control": "no-store",
        },
    )


def _export_name(baby: Baby, extension: str) -> str:
    """ "Gili-sleep-log-2026-12-07.xlsx": the baby's name (letters, digits, - and _ only, for
    every phone's file system) and today on the baby's clock. Letters of any script stay
    ("נועה-sleep-log-….xlsx"); ``content_disposition`` makes the header safe for them (#61)."""
    safe = "".join(ch for ch in baby.name if ch.isalnum() or ch in " -_").strip() or "baby"
    today = datetime.now(UTC).astimezone(ZoneInfo(baby.timezone)).date().isoformat()
    return f"{safe.replace(' ', '-')}-sleep-log-{today}.{extension}"


@router.get("/export.xlsx", response_class=Response)
def export_excel(db: DB, access: ReadAccess) -> Response:
    """The whole log as an Excel file (parents, and consultants while their access lasts).
    A parent's download stops an overdue sleep first, like their other reads (#29, #208);
    a consultant's file shows it ending at its automatic stop, unsaved (#176)."""
    _close_overdue_for_parent(db, access)
    data = export.build_workbook(db, access.baby, auto_stop_shown=access.role != Role.PARENT)
    return _download(data, XLSX_TYPE, _export_name(access.baby, "xlsx"))


@router.get("/export.csv", response_class=Response)
def export_csv(db: DB, access: ReadAccess) -> Response:
    """The "Sleep log" sheet as a CSV file (#38): the same columns and rows as the Excel file.
    Parents, and consultants while their access lasts; an overdue sleep as in the Excel file."""
    _close_overdue_for_parent(db, access)
    data = export.build_csv(db, access.baby, auto_stop_shown=access.role != Role.PARENT)
    return _download(data, CSV_TYPE, _export_name(access.baby, "csv"))


@router.get("/import-template.csv", response_class=Response)
def import_template_csv(access: WriteAccess) -> Response:
    """The empty file to fill in and upload (#38): the export's "Sleep log" columns. Parents
    only, like the upload itself."""
    return _download(export.build_template_csv(), CSV_TYPE, "sleep-log-template.csv")


@router.get("/import-template.xlsx", response_class=Response)
def import_template_xlsx(access: WriteAccess) -> Response:
    """The empty Excel file to fill in and upload (#38), with a "How to fill in" sheet."""
    return _download(export.build_template_xlsx(), XLSX_TYPE, "sleep-log-template.xlsx")


def import_file(
    db: DB,
    access: WriteAccess,
    response: Response,
    file: UploadFile = File(description="A CSV or .xlsx file with the export's columns"),
    dry_run: bool = Query(default=False, description="Only check: return the preview"),
) -> SleepImportOut:
    """Upload sleeps from a CSV or Excel file (#38, slice 2). Parents only.

    ``dry_run=true``: 200 with the preview, each line "new", "duplicate" or "problem" with its
    problems; nothing is saved. Without it: the file is saved all or nothing through the same
    checks as ``/bulk`` (201), or 422 with every problem and nothing saved. A file that can't
    be used at all (not CSV or .xlsx, too big, a quotation mark in the wrong place, no "Fell
    asleep" column, too many rows) is a 422 with one problem whose ``loc`` is ``["file"]``;
    a request whose Content-Length is already too big gets the same "too big" before its
    body is read (``ImportSizeLimitRoute``).
    """
    _close_overdue_for_parent(db, access)  # as for start (#29)
    # One byte more than the limit is enough to tell the file is too big.
    data = file.file.read(tuning.IMPORT_MAX_BYTES + 1)
    try:
        out = sleep_import.import_file(db, access.baby, access.user, data, save=not dry_run)
    except sleep_import.ImportFileError as e:
        raise file_refused(e.problem) from e
    except sleep_bulk.BulkRowsInvalid as e:
        raise rows_invalid(e) from e
    if out.saved:
        response.status_code = status.HTTP_201_CREATED
    return out


# Added this way, not with @router.post, because only add_api_route takes a route class for
# one route: the early size check (ImportSizeLimitRoute) is for the upload alone.
router.add_api_route(
    "/import",
    import_file,
    methods=["POST"],
    responses={
        201: {"description": "Saved (without dry_run)"},
        422: {"description": "Nothing saved; `detail` lists each problem (a line, or the file)"},
    },
    route_class_override=ImportSizeLimitRoute,
)


@router.patch("/{sleep_id}")
def edit(db: DB, access: WriteAccess, sleep_id: uuid.UUID, body: SleepUpdate) -> SleepOut:
    s = _get_owned(db, access.baby.id, sleep_id)
    try:
        s = svc.update_session(
            db, s, body.start_at, body.end_at, body.note_change(), tags=body.tag_changes()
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
