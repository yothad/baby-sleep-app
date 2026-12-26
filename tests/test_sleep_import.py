"""Upload sleeps from a CSV or Excel file: ``POST /api/babies/{id}/sleep/import`` (#38, slice 2).

The rules under test:

* The file has the columns of the export's "Sleep log" sheet. Only **Fell asleep** and
  **Woke up** are needed; **Notes**, **Fell asleep where** and **Fell asleep how** are read
  when present; every other column (sleep day, minutes, how logged, ended, ...) is filled by
  the app and ignored. So an exported file can be edited and uploaded back, with or without
  the "Ended" column of #174 (files exported before it don't have it).
* Times in the file are wall-clock times **on the baby's clock** (as the export writes them).
* ``?dry_run=true`` returns the **preview**: each line "new", "duplicate" or "problem" with
  its problems, and a long-sleep flag. Nothing is saved.
* Without ``dry_run`` the file is saved through the same service as "Add several"
  (``services.sleep_bulk``): **all or nothing**, the 200-row limit, duplicates skipped.
* Duplicates match **to the minute**, so a file that lost the seconds of button sleeps (the
  export shows hh:mm) is still a duplicate when uploaded back.
* **Parents only** (``write_access``).

Synthetic babies only.
"""

import asyncio
import csv
import io
import json
import time
import tracemalloc
import uuid
import zipfile
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from baby_sleep import tuning
from baby_sleep.main import create_app
from baby_sleep.models import Baby, BabyMember, EndReason, SleepSession, SleepSource, User
from baby_sleep.schemas import BULK_MAX_ROWS
from baby_sleep.services import sleep_bulk, sleep_import
from baby_sleep.services.export import SLEEP_LOG_HEADERS
from tests.conftest import ClockAt, World, assert_stats_match_recompute, today_at
from tests.helpers import served_api_routes
from tests.test_export import one_sleep_of_each_ending

IL = ZoneInfo("Asia/Jerusalem")  # the synthetic baby's time zone (the default)
# A whole minute a few days back, on the baby's clock.
DAY = (datetime.now(IL) - timedelta(days=3)).replace(hour=0, minute=0, second=0, microsecond=0)
FMT = "%Y-%m-%d %H:%M"


def _at(hours: float, day: datetime = DAY) -> str:
    """A wall-clock time ``hours`` after midnight of ``day``, as the file writes it."""
    return (day + timedelta(hours=hours)).strftime(FMT)


def _csv(rows: list[list[str]], header: list[str] | None = None, delimiter: str = ",") -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=delimiter)
    w.writerow(header or ["Fell asleep", "Woke up", "Notes"])
    w.writerows(rows)
    return buf.getvalue().encode("utf-8")


def _xlsx(
    rows: list[list[Any]], header: list[str] | None = None, sheet: str = "Sleep log"
) -> bytes:
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = sheet
    ws.append(header or ["Fell asleep", "Woke up", "Notes"])
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _upload(
    client: TestClient,
    world: World,
    data: bytes,
    *,
    dry_run: bool = False,
    headers: dict[str, str] | None = None,
    name: str = "sleeps.csv",
    baby_id: str | None = None,
) -> Any:
    baby = baby_id or world.baby_id
    url = f"/api/babies/{baby}/sleep/import" + ("?dry_run=true" if dry_run else "")
    return client.post(
        url,
        files={"file": (name, data, "application/octet-stream")},
        headers=world.mom if headers is None else headers,
    )


def _count(factory: sessionmaker[Session], baby_id: str) -> int:
    with factory() as db:
        n = db.scalar(
            select(func.count())
            .select_from(SleepSession)
            .where(SleepSession.baby_id == uuid.UUID(baby_id))
        )
        return n or 0


def _sleeps(factory: sessionmaker[Session], baby_id: str) -> list[SleepSession]:
    with factory() as db:
        return list(
            db.scalars(
                select(SleepSession)
                .where(SleepSession.baby_id == uuid.UUID(baby_id))
                .order_by(SleepSession.start_at)
            )
        )


def _types(row: dict[str, Any]) -> list[str]:
    return [p["type"] for p in row["problems"]]


# ---------- preview ----------


def test_preview_lists_every_line_and_saves_nothing(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    data = _csv([[_at(20), _at(30.5), "grandma's"], [_at(37), _at(38.5), ""]])
    r = _upload(client, world, data, dry_run=True)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["saved"] is False
    assert (body["added"], body["skipped"], body["problems"]) == (2, 0, 0)
    first, second = body["rows"]
    assert first["line"] == 2 and second["line"] == 3  # the header is line 1
    assert first["status"] == "new" and first["notes"] == "grandma's"
    # Read on the baby's clock: 20:00 in Jerusalem.
    assert datetime.fromisoformat(first["start_at"]) == DAY.replace(hour=20).astimezone(UTC)
    assert second["notes"] is None
    assert _count(db_session_factory, world.baby_id) == 0


def test_preview_marks_problems_by_line_and_duplicates(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    logged = {
        "start_at": (DAY + timedelta(hours=13)).isoformat(),
        "end_at": (DAY + timedelta(hours=14)).isoformat(),
    }
    r = client.post(f"/api/babies/{world.baby_id}/sleep", json=logged, headers=world.mom)
    assert r.status_code == 201, r.text
    future = datetime.now(IL) + timedelta(days=2)
    data = _csv(
        [
            [_at(9), _at(10), "fine"],
            [_at(13), _at(14), "already logged"],
            ["06/12/2026 20:00", _at(21), ""],  # not a date the file format allows
            ["", _at(22), ""],
            [_at(16), _at(15), ""],  # wake-up before the start
            [_at(0, future), _at(1, future), ""],
            [_at(13.5), _at(15.5), "overlaps the logged nap"],
        ]
    )
    r = _upload(client, world, data, dry_run=True)
    assert r.status_code == 200, r.text
    body = r.json()
    rows = body["rows"]
    assert [x["status"] for x in rows] == [
        "new",
        "duplicate",
        "problem",
        "problem",
        "problem",
        "problem",
        "problem",
    ]
    assert (body["added"], body["skipped"], body["problems"]) == (1, 1, 5)
    assert _types(rows[2]) == ["bad_time"] and rows[2]["start_text"] == "06/12/2026 20:00"
    assert _types(rows[3]) == ["missing_value"]
    assert _types(rows[4]) == ["end_before_start"]
    assert _types(rows[5]) == ["start_in_future", "end_in_future"]
    assert _types(rows[6]) == ["overlaps_existing"]
    # Each problem says which line and field it is about.
    assert rows[3]["problems"][0]["loc"] == ["file", "rows", 3, "start_at"]
    assert _count(db_session_factory, world.baby_id) == 1


def test_preview_flags_a_very_long_sleep(client: TestClient, world: World) -> None:
    """The same long-sleep warning as the "Add several" form: a hint, not a block."""
    limit = tuning.BULK_LONG_SLEEP_MIN
    data = _csv(
        [
            [_at(1), _at(1 + limit / 60), "exactly the limit"],
            [_at(24 + 1), (DAY + timedelta(hours=25, minutes=limit + 1)).strftime(FMT), "longer"],
        ]
    )
    rows = _upload(client, world, data, dry_run=True).json()["rows"]
    assert [x["long"] for x in rows] == [False, True]
    assert {x["status"] for x in rows} == {"new"}


def test_rows_that_overlap_each_other_point_at_the_other_line(
    client: TestClient, world: World
) -> None:
    data = _csv([[_at(9), _at(11), ""], ["", "", ""], [_at(10), _at(12), ""]])
    rows = _upload(client, world, data, dry_run=True).json()["rows"]
    # The blank line 3 is skipped, but the line numbers stay those of the file.
    assert [x["line"] for x in rows] == [2, 4]
    assert _types(rows[0]) == ["overlaps_row"] and _types(rows[1]) == ["overlaps_row"]
    assert rows[0]["problems"][0]["ctx"] == {"other_row": 1}
    assert rows[1]["problems"][0]["ctx"] == {"other_row": 0}


# ---------- saving ----------


def test_import_saves_all_rows_with_their_tags(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    header = ["Fell asleep", "Woke up", "Notes", "Fell asleep where", "Fell asleep how"]
    data = _csv(
        [
            [_at(20), _at(30.5), "from the paper log", "crib", "on their own"],
            [_at(37), _at(38.5), "", "Stroller", ""],
        ],
        header,
    )
    r = _upload(client, world, data)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["saved"] is True and body["added"] == 2
    assert {x["status"] for x in body["rows"]} == {"added"}
    sleeps = _sleeps(db_session_factory, world.baby_id)
    assert len(sleeps) == 2
    night = sleeps[0]
    assert night.start_at == DAY.replace(hour=20).astimezone(UTC)
    assert night.duration_minutes == 630
    assert night.source.value == "manual" and night.end_reason is not None
    assert night.end_reason.value == "manual"
    assert night.notes == "from the paper log"
    assert night.fell_asleep_where is not None and night.fell_asleep_where.value == "crib"
    assert night.fell_asleep_how is not None and night.fell_asleep_how.value == "on_their_own"
    assert sleeps[1].fell_asleep_where is not None
    assert sleeps[1].fell_asleep_where.value == "stroller"
    assert sleeps[1].fell_asleep_how is None
    assert_stats_match_recompute(db_session_factory, world.baby_id)


def test_one_bad_line_saves_nothing(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    data = _csv([[_at(9), _at(10), ""], [_at(11), "soon", ""]])
    r = _upload(client, world, data)
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert [(p["loc"], p["type"]) for p in detail] == [(["file", "rows", 1, "end_at"], "bad_time")]
    assert _count(db_session_factory, world.baby_id) == 0


def test_uploading_the_same_file_twice_adds_nothing_new(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    data = _csv([[_at(20), _at(30.5), ""], [_at(37), _at(38.5), ""]])
    assert _upload(client, world, data).status_code == 201
    r = _upload(client, world, data)
    assert r.status_code == 201, r.text
    assert (r.json()["added"], r.json()["skipped"]) == (0, 2)
    assert _count(db_session_factory, world.baby_id) == 2


def test_tag_words_that_are_not_on_the_list_are_problems(client: TestClient, world: World) -> None:
    header = ["Fell asleep", "Woke up", "Fell asleep where", "Fell asleep how"]
    data = _csv([[_at(9), _at(10), "sofa", "patting"]], header)
    rows = _upload(client, world, data, dry_run=True).json()["rows"]
    assert _types(rows[0]) == ["bad_tag", "bad_tag"]
    assert [p["loc"][3] for p in rows[0]["problems"]] == ["fell_asleep_where", "fell_asleep_how"]


def test_a_note_too_long_is_a_problem(client: TestClient, world: World) -> None:
    data = _csv([[_at(9), _at(10), "x" * 2001]])
    rows = _upload(client, world, data, dry_run=True).json()["rows"]
    assert _types(rows[0]) == ["note_too_long"]


# ---------- the file itself ----------


def test_excel_file_with_real_dates_is_read(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    start = (DAY + timedelta(hours=20)).replace(tzinfo=None)
    data = _xlsx([[start, start + timedelta(hours=10), "from Excel"], [None, None, None]])
    r = _upload(client, world, data, name="sleeps.xlsx")
    assert r.status_code == 201, r.text
    assert r.json()["added"] == 1
    assert _sleeps(db_session_factory, world.baby_id)[0].duration_minutes == 600


def test_excel_reads_the_sleep_log_sheet_when_there_are_several(
    client: TestClient, world: World
) -> None:
    wb = Workbook()
    first = wb.active
    assert first is not None
    first.title = "How to fill in"
    first.append(["Nothing here"])
    log = wb.create_sheet("Sleep log")
    log.append(["Fell asleep", "Woke up"])
    log.append([_at(9), _at(10)])
    buf = io.BytesIO()
    wb.save(buf)
    r = _upload(client, world, buf.getvalue(), dry_run=True, name="x.xlsx")
    assert r.status_code == 200, r.text
    assert r.json()["added"] == 1


def test_semicolons_and_a_byte_order_mark_are_fine(client: TestClient, world: World) -> None:
    data = "﻿".encode() + _csv([[_at(9), _at(10), "שינה בעגלה"]], delimiter=";")
    r = _upload(client, world, data, dry_run=True)
    assert r.status_code == 200, r.text
    assert r.json()["rows"][0]["notes"] == "שינה בעגלה"


def test_headers_are_matched_without_case_or_spaces(client: TestClient, world: World) -> None:
    data = _csv([["x", _at(9), _at(10)]], [" sleep day", "FELL ASLEEP ", "woke up"])
    assert _upload(client, world, data, dry_run=True).json()["added"] == 1


@pytest.mark.parametrize(
    ("data", "kind"),
    [
        (b"", "no_rows"),
        (b"Fell asleep,Woke up\n", "no_rows"),
        (b"Start,End\n2026-01-01 10:00,2026-01-01 11:00\n", "missing_columns"),
        ("Fell asleep,Woke up\n".encode("utf-16"), "unreadable"),
        (b"PK\x03\x04 not really a zip", "unreadable"),
        (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1 old Excel", "unreadable"),
    ],
)
def test_files_that_cannot_be_read_get_one_clear_problem(
    client: TestClient, world: World, data: bytes, kind: str
) -> None:
    r = _upload(client, world, data, dry_run=True)
    assert r.status_code == 422, r.text
    (problem,) = r.json()["detail"]
    assert problem["loc"] == ["file"] and problem["type"] == kind and problem["msg"]


def _lines(n: int, start: datetime) -> list[list[str]]:
    """``n`` one-hour sleeps, one every 6 hours from ``start``."""
    return [[_at(i * 6, start), _at(i * 6 + 1, start), ""] for i in range(n)]


def test_more_new_rows_than_the_limit_are_refused(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    rows = _lines(BULK_MAX_ROWS + 1, DAY - timedelta(days=200))
    for dry_run in (True, False):
        r = _upload(client, world, _csv(rows), dry_run=dry_run)
        assert r.status_code == 422
        (problem,) = r.json()["detail"]
        assert problem["loc"] == ["file"] and problem["type"] == "too_many_new"
        assert problem["ctx"] == {"max": BULK_MAX_ROWS, "rows": BULK_MAX_ROWS + 1}
    assert _count(db_session_factory, world.baby_id) == 0


def test_a_full_export_uploads_back_and_adds_at_most_the_limit(
    client: TestClient,
    world: World,
    db_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Yotam's decision on #182: duplicates don't count toward the 200 new sleeps a file may
    add, so a whole export (here 1,800 sleeps) with 200 new ones is accepted."""
    start = DAY - timedelta(days=510)
    rows = _lines(tuning.IMPORT_MAX_FILE_ROWS, start)
    logged = rows[: tuning.IMPORT_MAX_FILE_ROWS - BULK_MAX_ROWS]
    for k in range(0, len(logged), BULK_MAX_ROWS):  # in batches, through the form's endpoint
        batch = [
            {
                "start_at": datetime.strptime(a, FMT).replace(tzinfo=IL).isoformat(),
                "end_at": datetime.strptime(b, FMT).replace(tzinfo=IL).isoformat(),
            }
            for a, b, _ in logged[k : k + BULK_MAX_ROWS]
        ]
        r = client.post(
            f"/api/babies/{world.baby_id}/sleep/bulk", json={"rows": batch}, headers=world.mom
        )
        assert r.status_code == 201, r.text

    r = _upload(client, world, _csv(rows))
    assert r.status_code == 201, r.text
    assert (r.json()["added"], r.json()["skipped"]) == (BULK_MAX_ROWS, len(logged))
    assert _count(db_session_factory, world.baby_id) == tuning.IMPORT_MAX_FILE_ROWS

    # The whole log exported and uploaded back: 2,000 lines, all duplicates, from CSV and
    # from Excel (which keeps every line, not only the first 201). Each line is looked up
    # once, not compared with every logged sleep (2,000,000 comparisons, ~15 s: review of
    # #182).
    calls = 0
    key = sleep_bulk.minute_key

    def counted(start: datetime, end: datetime) -> tuple[datetime, datetime]:
        nonlocal calls
        calls += 1
        return key(start, end)

    monkeypatch.setattr(sleep_bulk, "minute_key", counted)
    for path, name in (("export.csv", "log.csv"), ("export.xlsx", "log.xlsx")):
        exported = client.get(f"/api/babies/{world.baby_id}/sleep/{path}", headers=world.mom)
        calls = 0
        began = time.monotonic()
        r = _upload(client, world, exported.content, dry_run=True, name=name)
        assert time.monotonic() - began < 5, name
        assert r.status_code == 200, (name, r.text)
        assert r.json()["skipped"] == tuning.IMPORT_MAX_FILE_ROWS and r.json()["added"] == 0
        assert calls <= 2 * tuning.IMPORT_MAX_FILE_ROWS + 10, (name, calls)


def _peak_upload(client: TestClient, world: World, data: bytes) -> tuple[Any, float, int]:
    """The answer to a preview of ``data``, the seconds it took and the peak memory."""
    tracemalloc.start()
    try:
        began = time.monotonic()
        r = _upload(client, world, data, dry_run=True)
        took = time.monotonic() - began
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return r, took, peak


def test_2000_identical_new_lines_are_refused_fast(client: TestClient, world: World) -> None:
    """Every pair of them overlaps: 1,000 such lines took 37.6 s and 1.8 GB before the
    new-sleep limit was checked first (review of #182)."""
    rows = [[_at(9), _at(10), ""]] * tuning.IMPORT_MAX_FILE_ROWS
    r, took, peak = _peak_upload(client, world, _csv(rows))
    assert r.status_code == 422
    assert r.json()["detail"][0]["type"] == "too_many_new"
    assert took < 5
    assert peak < 60_000_000, peak


def test_identical_lines_each_name_one_line_they_overlap(client: TestClient, world: World) -> None:
    rows = [[_at(9), _at(10), ""]] * BULK_MAX_ROWS
    r, took, peak = _peak_upload(client, world, _csv(rows))
    assert r.status_code == 200, r.text
    lines = r.json()["rows"]
    assert all(_types(x) == ["overlaps_row"] for x in lines)
    # The first line names the second; every other line names the first (file line 2).
    assert lines[0]["problems"][0]["ctx"] == {"other_row": 1}
    assert {x["problems"][0]["ctx"]["other_row"] for x in lines[1:]} == {0}
    assert took < 5
    assert peak < 60_000_000, peak


def test_the_new_count_leaves_out_the_running_sleep_and_duplicates_with_a_problem(
    client: TestClient, world: World
) -> None:
    """200 new lines, the running sleep as "still asleep", and a sleep already in the log
    with a bad tag: 200 new, so no "too many new" (the bad tag is that line's problem)."""
    start = DAY - timedelta(days=200)
    rows = _lines(BULK_MAX_ROWS + 1, start)
    assert _upload(client, world, _csv(rows[-1:])).status_code == 201
    r = client.post(f"/api/babies/{world.baby_id}/sleep/start", headers=world.mom)
    assert r.status_code in (200, 201), r.text
    began = datetime.fromisoformat(r.json()["start_at"]).astimezone(IL).strftime(FMT)
    header = ["Fell asleep", "Woke up", "Notes", "Fell asleep where"]
    lines = [[*x, ""] for x in rows[:-1]]
    lines += [[*rows[-1][:3], "on the moon"], [began, "still asleep", "", ""]]
    r = _upload(client, world, _csv(lines, header=header), dry_run=True)
    assert r.status_code == 200, r.text
    statuses = [x["status"] for x in r.json()["rows"]]
    assert statuses == ["new"] * BULK_MAX_ROWS + ["problem", "duplicate"]


def test_201_new_rows_among_duplicates_are_refused(client: TestClient, world: World) -> None:
    start = DAY - timedelta(days=200)
    rows = _lines(BULK_MAX_ROWS + 11, start)
    assert _upload(client, world, _csv(rows[:10])).status_code == 201
    r = _upload(client, world, _csv(rows), dry_run=True)
    assert r.status_code == 422
    assert r.json()["detail"][0]["type"] == "too_many_new"
    assert r.json()["detail"][0]["ctx"] == {"max": BULK_MAX_ROWS, "rows": BULK_MAX_ROWS + 1}
    # One fewer new line is fine.
    assert _upload(client, world, _csv(rows[:-1]), dry_run=True).status_code == 200


def test_more_rows_than_a_file_may_have_are_refused(client: TestClient, world: World) -> None:
    rows = _lines(tuning.IMPORT_MAX_FILE_ROWS + 1, DAY - timedelta(days=600))
    r = _upload(client, world, _csv(rows), dry_run=True)
    assert r.status_code == 422
    (problem,) = r.json()["detail"]
    assert problem["type"] == "too_many_rows"
    assert problem["ctx"] == {
        "max": tuning.IMPORT_MAX_FILE_ROWS,
        "rows": tuning.IMPORT_MAX_FILE_ROWS + 1,
    }


def test_the_sheet_row_cap_stays_above_the_file_row_limit() -> None:
    assert tuning.IMPORT_MAX_SHEET_ROWS > tuning.IMPORT_MAX_FILE_ROWS + 1


def test_a_file_too_big_is_refused(client: TestClient, world: World) -> None:
    data = b"Fell asleep,Woke up\n" + b"x" * tuning.IMPORT_MAX_BYTES
    r = _upload(client, world, data, dry_run=True)
    assert r.status_code == 422
    assert r.json()["detail"][0]["type"] == "too_big"


def test_an_excel_file_that_unpacks_too_big_is_refused(client: TestClient, world: World) -> None:
    """A small zip can unpack to gigabytes: the sizes inside are checked before reading."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/sharedStrings.xml", b"a" * (tuning.IMPORT_MAX_UNPACKED_BYTES + 1))
    assert len(buf.getvalue()) < tuning.IMPORT_MAX_BYTES
    r = _upload(client, world, buf.getvalue(), dry_run=True, name="bomb.xlsx")
    assert r.status_code == 422
    assert r.json()["detail"][0]["type"] == "too_big"


# ---------- times on the baby's clock ----------


def test_a_time_skipped_by_the_spring_clock_change_is_a_problem(
    client: TestClient, world: World
) -> None:
    """Jerusalem moved from 02:00 to 03:00 on 27 Mar 2026: 02:30 never happened there."""
    data = _csv([["2026-03-27 02:30", "2026-03-27 06:00", ""]])
    rows = _upload(client, world, data, dry_run=True).json()["rows"]
    assert _types(rows[0]) == ["clock_gap"]


def test_a_night_across_the_spring_clock_change_keeps_its_real_length(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    data = _csv([["2026-03-26 20:00", "2026-03-27 06:00", ""]])
    assert _upload(client, world, data).status_code == 201
    assert _sleeps(db_session_factory, world.baby_id)[0].duration_minutes == 540


def test_a_time_with_its_own_offset_keeps_it(client: TestClient, world: World) -> None:
    data = _csv([[(DAY + timedelta(hours=9)).astimezone(UTC).isoformat(), _at(10), ""]])
    row = _upload(client, world, data, dry_run=True).json()["rows"][0]
    assert row["status"] == "new"
    assert datetime.fromisoformat(row["start_at"]) == DAY.replace(hour=9).astimezone(UTC)


# ---------- round trip with the export ----------


def test_an_exported_file_uploads_back_as_duplicates(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """Export → upload back: every sleep is a duplicate, the running one included, also for
    button sleeps that carry seconds (the CSV has whole minutes)."""
    with_seconds = DAY + timedelta(hours=9, seconds=37)
    client.post(
        f"/api/babies/{world.baby_id}/sleep",
        json={
            "start_at": with_seconds.isoformat(),
            "end_at": (with_seconds + timedelta(minutes=50, seconds=11)).isoformat(),
            "notes": "=1+1",
        },
        headers=world.mom,
    )
    client.post(f"/api/babies/{world.baby_id}/sleep/start", headers=world.mom)

    for path, name in (("export.csv", "log.csv"), ("export.xlsx", "log.xlsx")):
        exported = client.get(f"/api/babies/{world.baby_id}/sleep/{path}", headers=world.mom)
        assert exported.status_code == 200
        r = _upload(client, world, exported.content, dry_run=True, name=name)
        assert r.status_code == 200, (name, r.text)
        assert [x["status"] for x in r.json()["rows"]] == ["duplicate", "duplicate"], name
    assert _count(db_session_factory, world.baby_id) == 2


def _log_within_a_minute(client: TestClient, world: World, start: datetime, end: datetime) -> None:
    """A SLEEP / WAKE UP double tap left in the log (not undone): both inside one minute."""
    r = client.post(
        f"/api/babies/{world.baby_id}/sleep",
        json={"start_at": start.isoformat(), "end_at": end.isoformat()},
        headers=world.mom,
    )
    assert r.status_code == 201, r.text


def test_an_exported_csv_with_a_sleep_shorter_than_a_minute_uploads_back(
    client: TestClient, world: World
) -> None:
    """#237 (QA's test): a 20 s sleep is written to the CSV as 10:00 - 10:00. Uploaded back
    unchanged, it is a duplicate, not a problem that stops the whole file from saving."""
    start = DAY + timedelta(hours=10, seconds=5)
    _log_within_a_minute(client, world, start, start + timedelta(seconds=20))
    exported = client.get(f"/api/babies/{world.baby_id}/sleep/export.csv", headers=world.mom)
    r = _upload(client, world, exported.content, dry_run=True, name="log.csv")
    assert r.status_code == 200, r.text
    assert [row["status"] for row in r.json()["rows"]] == ["duplicate"]


def test_an_exported_csv_with_a_short_sleep_and_a_new_line_saves_the_new_line(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """#237: the same file with one line added by the parent: the new line is saved, the short
    sleep skipped, and no 422 (the save is all or nothing)."""
    start = DAY + timedelta(hours=10, seconds=5)
    _log_within_a_minute(client, world, start, start + timedelta(seconds=20))
    exported = client.get(f"/api/babies/{world.baby_id}/sleep/export.csv", headers=world.mom)
    table = list(csv.reader(io.StringIO(exported.content.decode("utf-8-sig"))))
    header = table[0]
    new_line = [""] * len(header)
    new_line[header.index("Fell asleep")] = _at(13)
    new_line[header.index("Woke up")] = _at(14)
    r = _upload(client, world, _csv([*table[1:], new_line], header=header), name="log.csv")
    assert r.status_code == 201, r.text
    body = r.json()
    assert [x["status"] for x in body["rows"]] == ["duplicate", "added"]
    assert (body["added"], body["skipped"], body["problems"]) == (1, 1, 0)
    assert _count(db_session_factory, world.baby_id) == 2


def test_an_exported_excel_with_a_sleep_under_a_second_uploads_back(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """#237: Excel keeps the seconds, but a sleep under one second (10:00:05.1 - 10:00:05.4)
    is written 10:00:05 - 10:00:05. Uploaded back it is a duplicate too."""
    start = DAY + timedelta(hours=10, seconds=5, milliseconds=100)
    _log_within_a_minute(client, world, start, start + timedelta(milliseconds=300))
    exported = client.get(f"/api/babies/{world.baby_id}/sleep/export.xlsx", headers=world.mom)
    r = _upload(client, world, exported.content, dry_run=True, name="log.xlsx")
    assert r.status_code == 200, r.text
    assert [row["status"] for row in r.json()["rows"]] == ["duplicate"]
    r = _upload(client, world, exported.content, name="log.xlsx")
    assert r.status_code == 201 and r.json()["skipped"] == 1, r.text
    assert _count(db_session_factory, world.baby_id) == 1


@pytest.mark.parametrize(
    ("start", "seconds", "name"),
    [
        # Under a second, from .5 s on: both times round up to 08:00:06, after the logged
        # sleep woke up (QA, round 2).
        (datetime(2026, 11, 3, 8, 0, 5, 700_000, tzinfo=UTC), 0.1, "log.xlsx"),
        # The second 01:30 of the autumn night in Jerusalem: a reading of the line that
        # ends at 01:30:00, before the logged sleep starts (QA, round 2).
        (datetime(2026, 10, 24, 23, 30, 5, tzinfo=UTC), 20, "log.csv"),
    ],
)
def test_a_short_sleep_at_the_edge_of_its_minute_uploads_back(
    client: TestClient, world: World, start: datetime, seconds: float, name: str
) -> None:
    """#237: the log search reaches the whole minute of the line, both ends, so the short
    sleep is found and the exported line is a duplicate, not end_before_start."""
    _log_within_a_minute(client, world, start, start + timedelta(seconds=seconds))
    fmt = name.rsplit(".", 1)[1]
    exported = client.get(f"/api/babies/{world.baby_id}/sleep/export.{fmt}", headers=world.mom)
    r = _upload(client, world, exported.content, dry_run=True, name=name)
    assert r.status_code == 200, r.text
    assert [row["status"] for row in r.json()["rows"]] == ["duplicate"]


@pytest.mark.parametrize(
    ("logged_at", "line"),
    [
        (None, (10, 10)),  # 10:00 - 10:00 with nothing logged at that minute
        (10, (10, 9)),  # 10:00 - 09:00, whatever is logged
    ],
)
def test_a_line_whose_wake_up_is_not_after_its_start_stays_a_problem(
    client: TestClient,
    world: World,
    db_session_factory: sessionmaker[Session],
    logged_at: int | None,
    line: tuple[int, int],
) -> None:
    """#237: only a same-minute line that matches a logged sleep is a duplicate."""
    if logged_at is not None:
        start = DAY + timedelta(hours=logged_at, seconds=5)
        _log_within_a_minute(client, world, start, start + timedelta(seconds=20))
    before = _count(db_session_factory, world.baby_id)
    data = _csv([[_at(line[0]), _at(line[1]), ""], [_at(13), _at(14), ""]])
    preview = _upload(client, world, data, dry_run=True)
    assert preview.status_code == 200, preview.text
    rows = preview.json()["rows"]
    assert [x["status"] for x in rows] == ["problem", "new"]
    assert _types(rows[0]) == ["end_before_start"]
    saved = _upload(client, world, data)
    assert saved.status_code == 422, saved.text
    assert [p["type"] for p in saved.json()["detail"]] == ["end_before_start"]
    assert _count(db_session_factory, world.baby_id) == before


def _without_last_column(data: bytes, name: str) -> bytes:
    """An exported file with its last column ("Ended") taken off: a file exported before #174."""
    if name.endswith(".csv"):
        rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))
        assert rows[0][-1] == "Ended"
        return _csv([r[:-1] for r in rows[1:]], header=rows[0][:-1])
    wb = load_workbook(io.BytesIO(data))
    ws = wb["Sleep log"]
    assert ws.cell(1, ws.max_column).value == "Ended"
    ws.delete_cols(ws.max_column)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_an_export_with_or_without_the_ended_column_uploads_back_as_duplicates(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """#174: the "Ended" column (button / automatic / typed) is ignored by the upload, so a
    new export and one from before the column both round-trip: every sleep a duplicate (the
    running one too), whatever way it ended, and nothing saved."""
    one_sleep_of_each_ending(client, world, db_session_factory)
    for path, name in (("export.csv", "log.csv"), ("export.xlsx", "log.xlsx")):
        exported = client.get(f"/api/babies/{world.baby_id}/sleep/{path}", headers=world.mom)
        assert exported.status_code == 200
        for data in (exported.content, _without_last_column(exported.content, name)):
            r = _upload(client, world, data, name=name)
            assert r.status_code == 201, (name, r.text)
            body = r.json()
            assert [x["status"] for x in body["rows"]] == ["duplicate"] * 4, (name, body)
            assert (body["added"], body["skipped"], body["problems"]) == (0, 4, 0), name
    assert _count(db_session_factory, world.baby_id) == 4


def test_the_ended_column_of_a_new_line_is_ignored(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """Whatever "Ended" says in a file (even "automatic" or a stray word), an uploaded sleep
    was typed in: it is saved as ended by hand, and the cell never makes a problem."""
    header = ["Fell asleep", "Woke up", "Ended"]
    data = _csv([[_at(9), _at(10), "automatic"], [_at(13), _at(14), "whenever"]], header=header)
    r = _upload(client, world, data)
    assert r.status_code == 201, r.text
    assert r.json()["added"] == 2
    sleeps = _sleeps(db_session_factory, world.baby_id)
    assert [s.end_reason for s in sleeps] == [EndReason.MANUAL, EndReason.MANUAL]


def test_a_line_with_seconds_matches_a_sleep_to_the_minute(
    client: TestClient, world: World
) -> None:
    """To the minute everywhere (Yotam's decision on #182): seconds on either side don't
    make a line new."""
    assert _upload(client, world, _csv([[_at(9), _at(10), ""]])).status_code == 201
    data = _csv([[_at(9) + ":45", _at(10) + ":05", ""]])
    rows = _upload(client, world, data, dry_run=True).json()["rows"]
    assert rows[0]["status"] == "duplicate"


def _log(client: TestClient, world: World, baby_id: str, start: str, end: str) -> None:
    r = client.post(
        f"/api/babies/{baby_id}/sleep",
        json={"start_at": start, "end_at": end},
        headers=world.mom,
    )
    assert r.status_code == 201, r.text


@pytest.mark.parametrize(
    ("tz", "day", "first", "second"),
    [
        # Jerusalem moved back from 02:00 to 01:00 on 25 Oct 2026; New York on 1 Nov 2026.
        ("Asia/Jerusalem", "2026-10-25", "+03:00", "+02:00"),
        ("America/New_York", "2026-11-01", "-04:00", "-05:00"),
    ],
)
def test_an_export_with_sleeps_in_the_repeated_hour_uploads_back_as_duplicates(
    client: TestClient,
    world: World,
    db_session_factory: sessionmaker[Session],
    tz: str,
    day: str,
    first: str,
    second: str,
) -> None:
    """Option (b) on #182: the file says 01:40 for a sleep in the second 01:xx. Read as the
    first 01:40 it would overlap its own sleep; the second reading makes it a duplicate."""
    r = client.post("/api/babies", json={"name": "Fold", "timezone": tz}, headers=world.mom)
    assert r.status_code in (200, 201), r.text
    baby = r.json()["id"]
    # In the first hour into the second, wholly in the second, and from the first hour on.
    _log(client, world, baby, f"{day}T00:30:00{first}", f"{day}T01:40:00{second}")
    _log(client, world, baby, f"{day}T01:45:00{second}", f"{day}T01:55:00{second}")
    _log(client, world, baby, f"{day}T22:00:00{second}", f"{day}T23:00:00{second}")

    for path, name in (("export.csv", "log.csv"), ("export.xlsx", "log.xlsx")):
        exported = client.get(f"/api/babies/{baby}/sleep/{path}", headers=world.mom)
        r = _upload(client, world, exported.content, dry_run=True, name=name, baby_id=baby)
        assert r.status_code == 200, (name, r.text)
        rows = r.json()["rows"]
        assert [x["status"] for x in rows] == ["duplicate"] * 3, (name, rows)
        r = _upload(client, world, exported.content, name=name, baby_id=baby)
        assert r.status_code == 201 and r.json()["added"] == 0, (name, r.text)
    assert _count(db_session_factory, baby) == 3


def test_an_excel_time_near_a_minute_in_the_second_repeated_hour_uploads_back(
    client: TestClient, world: World
) -> None:
    """#207 inside the repeated hour: a sleep 00:40 -> the second 01:30:59.7 (25 Oct 2026,
    Jerusalem) is exported to Excel as 01:30:59.7. Only the cut time (01:30:59) read the
    second way is the logged sleep, so both kinds of other reading must be tried together."""
    _log(client, world, world.baby_id, "2026-10-25T00:40:00+03:00", "2026-10-25T01:30:59.700+02:00")
    exported = client.get(f"/api/babies/{world.baby_id}/sleep/export.xlsx", headers=world.mom)
    rows = _upload(client, world, exported.content, dry_run=True, name="log.xlsx").json()["rows"]
    assert [x["status"] for x in rows] == ["duplicate"], rows


def test_an_excel_time_rounded_into_the_spring_gap_is_read_cut(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """#207 on the spring night (Jerusalem, 27 Mar 2026, 02:00 -> 03:00): a wake-up at
    01:59:59.7 rounds to 02:00:00, a time that doesn't exist. Cut, it is 01:59:59, so the
    exported line is the logged sleep (a duplicate), not a "clock gap" that blocks the file."""
    _log(client, world, world.baby_id, "2026-03-27T01:00:00+02:00", "2026-03-27T01:59:59.700+02:00")
    exported = client.get(f"/api/babies/{world.baby_id}/sleep/export.xlsx", headers=world.mom)
    rows = _upload(client, world, exported.content, dry_run=True, name="log.xlsx").json()["rows"]
    assert [x["status"] for x in rows] == ["duplicate"], rows
    r = _upload(client, world, exported.content, name="log.xlsx")
    assert r.status_code == 201 and r.json()["added"] == 0, r.text
    assert _count(db_session_factory, world.baby_id) == 1


def test_a_sleep_waking_at_an_earlier_wall_time_in_the_repeated_hour_uploads_back(
    client: TestClient, world: World
) -> None:
    """01:50 (the first reading) to 01:10 (the second): 20 minutes, though the wall clock
    goes back. The chosen readings are compared as instants, so it is no "wake-up before
    start" but a duplicate."""
    _log(client, world, world.baby_id, "2026-10-25T01:50:00+03:00", "2026-10-25T01:10:00+02:00")
    for path, name in (("export.csv", "log.csv"), ("export.xlsx", "log.xlsx")):
        exported = client.get(f"/api/babies/{world.baby_id}/sleep/{path}", headers=world.mom)
        rows = _upload(client, world, exported.content, dry_run=True, name=name).json()["rows"]
        assert [x["status"] for x in rows] == ["duplicate"], (name, rows)


def test_still_asleep_matches_a_running_sleep_from_the_repeated_hour(
    world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """A running sleep that began at the second 01:20 of 25 Oct 2026 (Jerusalem), exported
    as "01:20, still asleep": the line is that sleep. Called on the service with a ``now``
    that night, as the API would stop a sleep that old."""
    with db_session_factory() as db:
        baby = db.get(Baby, uuid.UUID(world.baby_id))
        user = db.scalars(select(User)).first()
        assert baby is not None and user is not None
        began = datetime.fromisoformat("2026-10-25T01:20:00+02:00")
        db.add(SleepSession(baby_id=baby.id, start_at=began, source=SleepSource.BUTTON))
        db.commit()
        data = _csv([["2026-10-25 01:20", "still asleep", ""]])
        now = datetime.fromisoformat("2026-10-25T03:00:00+02:00")
        out = sleep_import.import_file(db, baby, user, data, save=False, now=now)
        assert [r.status for r in out.rows] == ["duplicate"]
        assert out.rows[0].start_at == began


@pytest.mark.parametrize(
    ("tz", "day", "first"),
    [("Asia/Jerusalem", "2026-10-25", "+03:00"), ("America/New_York", "2026-11-01", "-04:00")],
)
def test_a_new_line_in_the_repeated_hour_is_the_first_reading(
    client: TestClient, world: World, tz: str, day: str, first: str
) -> None:
    r = client.post("/api/babies", json={"name": "Fold", "timezone": tz}, headers=world.mom)
    baby = r.json()["id"]
    data = _csv([[f"{day} 01:10", f"{day} 01:50", ""]])
    row = _upload(client, world, data, dry_run=True, baby_id=baby).json()["rows"][0]
    assert row["status"] == "new"
    assert datetime.fromisoformat(row["start_at"]) == datetime.fromisoformat(
        f"{day}T01:10:00{first}"
    )
    assert datetime.fromisoformat(row["end_at"]) == datetime.fromisoformat(f"{day}T01:50:00{first}")


def test_still_asleep_is_only_allowed_for_the_running_sleep(
    client: TestClient, world: World
) -> None:
    data = _csv([[_at(9), "still asleep", ""]])
    rows = _upload(client, world, data, dry_run=True).json()["rows"]
    assert _types(rows[0]) == ["still_asleep"]


def test_the_template_has_the_export_columns(client: TestClient, world: World) -> None:
    r = client.get(f"/api/babies/{world.baby_id}/sleep/import-template.csv", headers=world.mom)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    assert 'filename="sleep-log-template.csv"' in r.headers["content-disposition"]
    text = r.content.decode("utf-8-sig")
    assert next(csv.reader(io.StringIO(text))) == list(SLEEP_LOG_HEADERS)

    r = client.get(f"/api/babies/{world.baby_id}/sleep/import-template.xlsx", headers=world.mom)
    assert r.status_code == 200
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames[0] == "Sleep log"
    assert next(wb["Sleep log"].iter_rows(values_only=True)) == SLEEP_LOG_HEADERS
    assert wb["Sleep log"].max_row == 1
    # The empty template, filled in, uploads.
    ws = wb["Sleep log"]
    ws.append([None, None, _at(9), _at(10)])
    buf = io.BytesIO()
    wb.save(buf)
    assert _upload(client, world, buf.getvalue(), dry_run=True).json()["added"] == 1


# ---------- access ----------


def test_consultant_may_not_import(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    data = _csv([[_at(9), _at(10), ""]])
    assert _upload(client, world, data, headers=world.consultant).status_code == 403
    assert _upload(client, world, data, dry_run=True, headers=world.consultant).status_code == 403
    for name in ("import-template.csv", "import-template.xlsx"):
        url = f"/api/babies/{world.baby_id}/sleep/{name}"
        assert client.get(url, headers=world.consultant).status_code == 403
    assert _count(db_session_factory, world.baby_id) == 0


def test_ended_consultant_and_outsiders_get_404(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    data = _csv([[_at(9), _at(10), ""]])
    assert _upload(client, world, data, headers=world.stranger).status_code == 404
    url = f"/api/babies/{world.baby_id}/sleep/import"
    assert client.post(url, files={"file": ("a.csv", data)}).status_code == 401
    with db_session_factory() as db:
        m = db.get(BabyMember, uuid.UUID(world.consultant_member_id))
        assert m is not None
        m.access_until = datetime.now(UTC) - timedelta(minutes=1)
        db.commit()
    assert _upload(client, world, data, headers=world.consultant).status_code == 404
    assert _count(db_session_factory, world.baby_id) == 0


def test_a_bad_tag_does_not_hide_an_overlap(client: TestClient, world: World) -> None:
    """Every problem of a line is told at once: its times are checked against the log even
    when a tag is wrong, so fixing the tag doesn't reveal a second problem."""
    logged = {
        "start_at": (DAY + timedelta(hours=13, minutes=15)).isoformat(),
        "end_at": (DAY + timedelta(hours=14, minutes=30)).isoformat(),
    }
    r = client.post(f"/api/babies/{world.baby_id}/sleep", json=logged, headers=world.mom)
    assert r.status_code == 201, r.text
    header = ["Fell asleep", "Woke up", "Fell asleep where"]
    data = _csv([[_at(13), _at(14), "sofa"], [_at(13.25), _at(14.5), "sofa"]], header)
    rows = _upload(client, world, data, dry_run=True).json()["rows"]
    assert sorted(_types(rows[0])) == ["bad_tag", "overlaps_existing"]
    # The same times as the logged sleep, but a bad tag: a problem, not a duplicate.
    assert rows[1]["status"] == "problem" and _types(rows[1]) == ["bad_tag"]


# ---------- round 2 of the review: odd files must be refused fast, never crash ----------


def _sheet_bytes(fill: Any) -> bytes:
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Sleep log"
    ws.append(["Fell asleep", "Woke up"])
    fill(ws)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_an_excel_cell_far_down_the_sheet_is_refused_fast(client: TestClient, world: World) -> None:
    """openpyxl hands over every empty row before a far-away cell: a 5 KB file with one cell
    at row 1,000,000 must not keep the server busy (it used to take hours)."""
    data = _sheet_bytes(lambda ws: ws.cell(row=1_000_000, column=1, value="x"))
    assert len(data) < 10_000
    began = time.monotonic()
    r = _upload(client, world, data, dry_run=True, name="far.xlsx")
    assert time.monotonic() - began < 5
    assert r.status_code == 422
    assert r.json()["detail"][0]["type"] == "too_big"


def test_many_formatted_empty_rows_are_refused_fast(client: TestClient, world: World) -> None:
    def fill(ws: Any) -> None:
        for n in range(3, 20_003):
            ws.cell(row=n, column=1).number_format = "yyyy-mm-dd hh:mm"  # a style, no value

    began = time.monotonic()
    r = _upload(client, world, _sheet_bytes(fill), dry_run=True, name="blank.xlsx")
    assert time.monotonic() - began < 10
    assert r.status_code == 422
    assert r.json()["detail"][0]["type"] == "too_big"


def test_formatted_empty_rows_under_the_cap_are_fine(client: TestClient, world: World) -> None:
    def fill(ws: Any) -> None:
        ws.append([_at(9), _at(10)])
        for n in range(4, tuning.IMPORT_MAX_SHEET_ROWS):
            ws.cell(row=n, column=1).number_format = "yyyy-mm-dd hh:mm"

    r = _upload(client, world, _sheet_bytes(fill), dry_run=True, name="styled.xlsx")
    assert r.status_code == 200, r.text
    assert r.json()["added"] == 1


def test_too_many_rows_in_excel_gives_the_real_count(client: TestClient, world: World) -> None:
    start = DAY - timedelta(days=700)
    n = tuning.IMPORT_MAX_FILE_ROWS + 40

    def fill(ws: Any) -> None:
        for i in range(n):
            ws.append([_at(i * 6, start), _at(i * 6 + 1, start)])

    r = _upload(client, world, _sheet_bytes(fill), dry_run=True, name="big.xlsx")
    assert r.status_code == 422
    assert r.json()["detail"][0]["type"] == "too_many_rows"
    assert r.json()["detail"][0]["ctx"] == {"max": tuning.IMPORT_MAX_FILE_ROWS, "rows": n}


def test_a_csv_with_old_mac_line_endings_is_read(client: TestClient, world: World) -> None:
    """Excel for Mac's "CSV (Macintosh)" ends lines with CR alone."""
    data = f"Fell asleep,Woke up\r{_at(9)},{_at(10)}\r{_at(13)},{_at(14)}\r".encode()
    r = _upload(client, world, data, dry_run=True)
    assert r.status_code == 200, r.text
    assert r.json()["added"] == 2


def test_a_stray_carriage_return_in_a_cell_is_no_crash(client: TestClient, world: World) -> None:
    data = f"Fell asleep,Woke up,Notes\n{_at(9)},{_at(10)},one\rtwo\n".encode()
    r = _upload(client, world, data, dry_run=True)
    assert r.status_code == 200, r.text
    # The CR ends the line, as in a CR-only file: "two" is a line of its own, without times.
    assert [x["status"] for x in r.json()["rows"]] == ["new", "problem"]


def test_a_cell_longer_than_the_csv_module_allows_is_unreadable(
    client: TestClient, world: World
) -> None:
    data = _csv([[_at(9), _at(10), "x" * 200_000]])
    assert len(data) < tuning.IMPORT_MAX_BYTES
    r = _upload(client, world, data, dry_run=True)
    assert r.status_code == 422, r.text
    assert r.json()["detail"][0]["type"] == "unreadable"


def test_utf16_without_a_byte_order_mark_is_unreadable(client: TestClient, world: World) -> None:
    data = f"Fell asleep,Woke up\n{_at(9)},{_at(10)}\n".encode("utf-16-le")
    r = _upload(client, world, data, dry_run=True)
    assert r.status_code == 422
    assert r.json()["detail"][0]["type"] == "unreadable"


def test_a_date_without_a_time_is_refused(client: TestClient, world: World) -> None:
    """A date alone would silently mean midnight."""
    data = _csv([[DAY.strftime("%Y-%m-%d"), _at(10), ""]])
    rows = _upload(client, world, data, dry_run=True).json()["rows"]
    assert _types(rows[0]) == ["bad_time"]


def test_the_exports_apostrophe_is_taken_off_again(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """The CSV export writes a note "=1+1" as "'=1+1" (so no spreadsheet runs it). Uploaded
    as a new sleep, the note is "=1+1" again; an apostrophe before plain text stays."""
    data = _csv(
        [[_at(9), _at(10), "'=1+1"], [_at(11), _at(12), "'-tired"], [_at(13), _at(14), "'hi"]]
    )
    assert _upload(client, world, data).status_code == 201
    notes = [s.notes for s in _sleeps(db_session_factory, world.baby_id)]
    assert notes == ["=1+1", "-tired", "'hi"]


def test_excel_times_a_hair_early_are_rounded_to_the_second(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """Excel keeps times as fractions of a day, so 20:00 can come back as 19:59:59.6."""
    start = (DAY + timedelta(hours=20)).replace(tzinfo=None) - timedelta(milliseconds=400)
    data = _xlsx([[start, start + timedelta(hours=10)]])
    assert _upload(client, world, data, name="x.xlsx").status_code == 201
    saved = _sleeps(db_session_factory, world.baby_id)[0]
    assert saved.start_at == DAY.replace(hour=20).astimezone(UTC)


# #207: a button sleep can wake up (or start) 59.5 s or more past the minute. The Excel export
# writes that time with its seconds and milliseconds; read back, rounding it to the second
# made it the next minute (11:00:59.7 -> 11:01), so the line overlapped the sleep it is.
NEAR_A_MINUTE = [
    pytest.param(timedelta(seconds=10), timedelta(seconds=59, milliseconds=700), id="end-59.7"),
    pytest.param(timedelta(seconds=59, milliseconds=800), timedelta(seconds=5), id="start-59.8"),
    pytest.param(
        timedelta(seconds=59, milliseconds=500), timedelta(seconds=59, milliseconds=999), id="both"
    ),
]


@pytest.mark.parametrize(("start_s", "end_s"), NEAR_A_MINUTE)
@pytest.mark.parametrize(("path", "name"), [("export.xlsx", "log.xlsx"), ("export.csv", "log.csv")])
def test_an_export_with_seconds_near_a_whole_minute_uploads_back_as_duplicates(
    client: TestClient, world: World, start_s: timedelta, end_s: timedelta, path: str, name: str
) -> None:
    """#207: the sleep 10:00:xx -> 11:00:59.7 exported to Excel (with its seconds) or CSV
    (whole minutes) is, read back, still that sleep to the minute: a duplicate."""
    start = DAY + timedelta(hours=10) + start_s
    end = DAY + timedelta(hours=11) + end_s
    r = client.post(
        f"/api/babies/{world.baby_id}/sleep",
        json={"start_at": start.isoformat(), "end_at": end.isoformat()},
        headers=world.mom,
    )
    assert r.status_code == 201, r.text
    exported = client.get(f"/api/babies/{world.baby_id}/sleep/{path}", headers=world.mom)
    rows = _upload(client, world, exported.content, dry_run=True, name=name).json()["rows"]
    assert [x["status"] for x in rows] == ["duplicate"], rows


def test_a_csv_with_seconds_near_a_whole_minute_uploads_back_as_a_duplicate(
    client: TestClient, world: World
) -> None:
    """#207, the CSV side, guarding behaviour that was already right (this PR doesn't change
    it): a hand-made CSV that keeps the seconds (11:00:59.700) is read cut to the second, so
    it is the logged sleep 10:00:10 -> 11:00:59.7 to the minute."""
    start = DAY + timedelta(hours=10, seconds=10)
    end = DAY + timedelta(hours=11, seconds=59, milliseconds=700)
    client.post(
        f"/api/babies/{world.baby_id}/sleep",
        json={"start_at": start.isoformat(), "end_at": end.isoformat()},
        headers=world.mom,
    )
    text = "%Y-%m-%d %H:%M:%S.%f"
    data = _csv([[start.strftime(text), end.strftime(text), ""]])
    rows = _upload(client, world, data, dry_run=True).json()["rows"]
    assert [x["status"] for x in rows] == ["duplicate"], rows


def test_an_excel_export_with_seconds_near_a_minute_and_a_new_line_saves_the_new_line(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """#207: the upload is all or nothing, so one such line used to block the whole file
    (422 ``overlaps_existing``). Now the logged sleep is skipped and the new line saved."""
    end = DAY + timedelta(hours=11, seconds=59, milliseconds=700)
    client.post(
        f"/api/babies/{world.baby_id}/sleep",
        json={"start_at": (DAY + timedelta(hours=10)).isoformat(), "end_at": end.isoformat()},
        headers=world.mom,
    )
    exported = client.get(f"/api/babies/{world.baby_id}/sleep/export.xlsx", headers=world.mom)
    wb = load_workbook(io.BytesIO(exported.content))
    ws = wb["Sleep log"]
    new_start = (DAY + timedelta(hours=14)).replace(tzinfo=None)
    ws.append([None, None, new_start, new_start + timedelta(hours=1)])
    assert ws.cell(1, 3).value == "Fell asleep" and ws.cell(1, 4).value == "Woke up"
    buf = io.BytesIO()
    wb.save(buf)
    r = _upload(client, world, buf.getvalue(), name="log.xlsx")
    assert r.status_code == 201, r.text
    assert (r.json()["added"], r.json()["skipped"]) == (1, 1)
    assert _count(db_session_factory, world.baby_id) == 2


def test_a_new_excel_time_past_half_a_second_is_still_rounded_to_the_second(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """The fix only adds a second reading for the duplicate check: a new sleep at 20:00:59.7
    (not in the log) is saved as before, rounded to the second (20:01:00)."""
    start = (DAY + timedelta(hours=20, seconds=59, milliseconds=700)).replace(tzinfo=None)
    data = _xlsx([[start, start + timedelta(hours=1)]])
    assert _upload(client, world, data, name="x.xlsx").status_code == 201
    saved = _sleeps(db_session_factory, world.baby_id)[0]
    assert saved.start_at == DAY.replace(hour=20, minute=1).astimezone(UTC)


@pytest.mark.parametrize(("path", "name"), [("export.xlsx", "log.xlsx"), ("export.csv", "log.csv")])
def test_a_running_sleep_started_59_7_seconds_past_the_minute_uploads_back(
    client: TestClient, world: World, clock_at: ClockAt, path: str, name: str
) -> None:
    """#218: the running sleep (big button, so with seconds) started at 13:00:59.7 is, read
    back from the export, still that sleep: a duplicate, not "fill in the wake-up time"."""
    clock_at(today_at(14))
    started = today_at(13) + timedelta(seconds=59, milliseconds=700)
    r = client.post(
        f"/api/babies/{world.baby_id}/sleep/start",
        json={"at": started.isoformat()},
        headers=world.mom,
    )
    assert r.status_code in (200, 201), r.text
    exported = client.get(f"/api/babies/{world.baby_id}/sleep/{path}", headers=world.mom)
    rows = _upload(client, world, exported.content, dry_run=True, name=name).json()["rows"]
    assert [x["status"] for x in rows] == ["duplicate"], rows


def test_the_long_flag_counts_real_minutes_across_the_spring_change(
    client: TestClient, world: World
) -> None:
    """Jerusalem skipped 02:00-03:00 on 27 Mar 2026: 18:00 → 10:30 is 15 h 30 min asleep (not
    16 h 30 min), and 17:00 → 10:01 is 16 h 01 min."""
    data = _csv(
        [
            ["2026-03-26 18:00", "2026-03-27 10:30", ""],
            ["2026-03-27 17:00", "2026-03-28 10:01", ""],
        ]
    )
    rows = _upload(client, world, data, dry_run=True).json()["rows"]
    assert [x["long"] for x in rows] == [False, True]


def test_a_stray_cell_in_the_last_column_does_not_blow_up_memory(
    client: TestClient, world: World
) -> None:
    """openpyxl pads every row to the sheet's widest column: 5,000 one-cell rows plus one cell
    in column 16,384 used about 700 MB before only the first columns were read."""
    start = DAY - timedelta(days=400)

    def fill(ws: Any) -> None:
        for i in range(tuning.IMPORT_MAX_SHEET_ROWS - 2):
            ws.append([_at(i * 2, start)])
        ws.cell(row=2, column=16_384, value="far")

    data = _sheet_bytes(fill)
    tracemalloc.start()
    try:
        began = time.monotonic()
        r = _upload(client, world, data, dry_run=True, name="wide.xlsx")
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert time.monotonic() - began < 20
    assert peak < 150_000_000, peak  # was about 700 MB
    assert r.status_code == 422
    # Every non-blank row is still counted for the message.
    assert r.json()["detail"][0]["ctx"] == {
        "max": tuning.IMPORT_MAX_FILE_ROWS,
        "rows": tuning.IMPORT_MAX_SHEET_ROWS - 2,
    }


def test_only_the_first_columns_of_a_sheet_are_read() -> None:
    from baby_sleep.services.sleep_import import _xlsx_table

    def fill(ws: Any) -> None:
        ws.append([_at(9), _at(10)])
        ws.cell(row=3, column=16_384, value="far")

    table = _xlsx_table(_sheet_bytes(fill))
    assert max(len(row) for _, row in table.rows) <= tuning.IMPORT_MAX_COLUMNS
    # The header and the sleep; the row holding only the far cell is blank where it is read.
    assert table.count == 2


def test_semicolons_with_old_mac_line_endings(client: TestClient, world: World) -> None:
    """The separator is found on the first line, also when lines end in CR alone."""
    data = f"Fell asleep;Woke up;Notes\r{_at(9)};{_at(10)};a, b\r".encode()
    r = _upload(client, world, data, dry_run=True)
    assert r.status_code == 200, r.text
    assert r.json()["rows"][0]["notes"] == "a, b"


# ---------- times before the earliest sleep year (#156) ----------

# Each bad line as a CSV and an .xlsx cell: 1999 (an Excel date cell in the .xlsx), year 1
# (text: Excel dates can't go that far back), and year 1 with an offset, which is before year
# 1 in UTC. Year 1 overflowed (500) before the year check; 1999 was a 500 once the API's
# check reached the service's own SleepBulkRow (review on #233).
# Each line as CSV text cells, and as Excel cells (dates or text).
EARLY_LINES: dict[str, tuple[list[str], list[Any]]] = {
    "1999": (
        ["1999-12-31 21:00", "1999-12-31 22:00"],
        [datetime(1999, 12, 31, 21), datetime(1999, 12, 31, 22)],
    ),
    "year-1": (
        ["0001-01-01 03:30", "0001-01-01 04:30"],
        ["0001-01-01 03:30", "0001-01-01 04:30"],
    ),
    "year-1-offset": (
        ["0001-01-01T00:30:00+02:00", "0001-01-01T01:30:00+02:00"],
        ["0001-01-01T00:30:00+02:00", "0001-01-01T01:30:00+02:00"],
    ),
}


def _early_file(kind: str, which: str) -> tuple[bytes, str]:
    """A file with a good line, then the early line ``which``."""
    csv_cells, xlsx_cells = EARLY_LINES[which]
    if kind == "csv":
        return _csv([[_at(9), _at(10), ""], [*csv_cells, ""]]), "sleeps.csv"
    good = [DAY.replace(tzinfo=None) + timedelta(hours=h) for h in (9, 10)]
    return _xlsx([[*good, ""], [*xlsx_cells, ""]]), "sleeps.xlsx"


@pytest.mark.parametrize("which", list(EARLY_LINES))
@pytest.mark.parametrize("kind", ["csv", "xlsx"])
def test_a_time_before_2000_is_a_problem_of_its_line(
    client: TestClient,
    world: World,
    db_session_factory: sessionmaker[Session],
    kind: str,
    which: str,
) -> None:
    data, name = _early_file(kind, which)
    preview = _upload(client, world, data, dry_run=True, name=name)
    assert preview.status_code == 200, preview.text
    rows = preview.json()["rows"]
    assert rows[0]["status"] == "new" and rows[1]["status"] == "problem"
    assert _types(rows[1]) == ["too_early", "too_early"]
    assert [p["loc"][3] for p in rows[1]["problems"]] == ["start_at", "end_at"]
    assert "year 2000 or later" in rows[1]["problems"][0]["msg"]

    saved = _upload(client, world, data, name=name)
    assert saved.status_code == 422, saved.text
    detail = saved.json()["detail"]
    assert [(p["loc"], p["type"]) for p in detail] == [
        (["file", "rows", 1, "start_at"], "too_early"),
        (["file", "rows", 1, "end_at"], "too_early"),
    ]
    assert _count(db_session_factory, world.baby_id) == 0


def test_a_sleep_in_2000_uploads(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    r = _upload(client, world, _csv([["2000-01-01 21:00", "2000-01-01 22:00", ""]]))
    assert r.status_code == 201, r.text
    assert _count(db_session_factory, world.baby_id) == 1


@pytest.mark.parametrize(
    "cells",
    [
        ["9999-12-31T22:00:00-05:00", "9999-12-31T23:00:00-05:00"],  # its own offset
        ["9999-12-31 23:00", "9999-12-31 23:30"],  # on a baby clock behind UTC
    ],
)
def test_a_time_past_year_9999_in_utc_is_a_bad_time(
    client: TestClient, world: World, signup: Any, cells: list[str]
) -> None:
    """Past the last moment UTC can hold, the time can't be read: a line problem, not a 500."""
    h = signup("ny@x.com")
    baby = client.post(
        "/api/babies", headers=h, json={"name": "NY", "timezone": "America/New_York"}
    )
    assert baby.status_code == 201, baby.text
    data = _csv([[*cells, ""]])
    preview = _upload(client, world, data, dry_run=True, headers=h, baby_id=baby.json()["id"])
    assert preview.status_code == 200, preview.text
    assert _types(preview.json()["rows"][0]) == ["bad_time", "bad_time"]
    saved = _upload(client, world, data, headers=h, baby_id=baby.json()["id"])
    assert saved.status_code == 422, saved.text


@pytest.mark.parametrize(
    "lines",
    [
        [["2026-11-01 01:30", "9999-12-31 18:59", ""]],
        # Two such lines: the second is merged into the first one's search, a day past it.
        [
            ["2026-11-01 01:30", "9999-12-31 18:59", ""],
            ["2026-11-01 01:40", "2026-11-01 01:50", ""],
        ],
    ],
)
def test_an_ambiguous_line_ending_in_the_last_minute_utc_can_hold_is_not_a_500(
    client: TestClient, world: World, signup: Any, lines: list[list[str]]
) -> None:
    """The second-01:30 lookup searches a minute past the latest wake-up; at 9999-12-31 23:59
    UTC there is no minute after it, so the search stops there instead of overflowing (QA on
    #417). The line is still told as a problem, as on dev."""
    h = signup("ny-end@x.com")
    baby = client.post(
        "/api/babies", headers=h, json={"name": "NY", "timezone": "America/New_York"}
    )
    assert baby.status_code == 201, baby.text
    data = _csv(lines)
    preview = _upload(client, world, data, dry_run=True, headers=h, baby_id=baby.json()["id"])
    assert preview.status_code == 200, preview.text
    assert preview.json()["rows"][0]["problems"], preview.text
    saved = _upload(client, world, data, headers=h, baby_id=baby.json()["id"])
    assert saved.status_code == 422, saved.text


# ---------- quotes that can't be read (#247) ----------
# Each file is written out by hand: csv.writer would quote it properly.
HEADER = "Fell asleep,Woke up,Notes"


def _lines_csv(*lines: str, delimiter: str = ",") -> bytes:
    """A CSV file of these lines as typed, the header first; ``,`` becomes ``delimiter``."""
    return "\n".join([HEADER, *lines, ""]).replace(",", delimiter).encode()


def _assert_bad_quote(r: Any, line: int) -> None:
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == [
        {
            "loc": ["file"],
            "type": "bad_quote",
            "msg": sleep_import.BAD_QUOTE,
            "ctx": {"line": line},
        }
    ]


@pytest.mark.parametrize("delimiter", [",", ";", "\t"])
@pytest.mark.parametrize("dry_run", [True, False])
def test_a_quote_never_closed_names_its_line(
    client: TestClient,
    world: World,
    db_session_factory: sessionmaker[Session],
    delimiter: str,
    dry_run: bool,
) -> None:
    """Before #247 the note took in every line after it, silently: one sleep, a long note."""
    data = _lines_csv(
        f'{_at(9)},{_at(10)},"woke twice',
        f"{_at(13)},{_at(14)},",
        f"{_at(16)},{_at(17)},",
        delimiter=delimiter,
    )
    r = _upload(client, world, data, dry_run=dry_run)
    _assert_bad_quote(r, line=2)
    assert _count(db_session_factory, world.baby_id) == 0


@pytest.mark.parametrize("dry_run", [True, False])
def test_a_stray_quote_closed_on_a_later_line_names_where_it_opened(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session], dry_run: bool
) -> None:
    """Line 3's opening quote closes line 2's stray one, and text follows it: refused."""
    data = _lines_csv(
        f'{_at(9)},{_at(10)},"woke twice',
        f'{_at(13)},{_at(14)},"teething"',
        f"{_at(16)},{_at(17)},",
    )
    _assert_bad_quote(_upload(client, world, data, dry_run=dry_run), line=2)
    assert _count(db_session_factory, world.baby_id) == 0


def test_text_right_after_a_closing_quote_is_refused(client: TestClient, world: World) -> None:
    data = _lines_csv(f"{_at(9)},{_at(10)},fine", f'{_at(13)},{_at(14)},"teething" again')
    _assert_bad_quote(_upload(client, world, data, dry_run=True), line=3)


def test_the_line_of_a_bad_quote_counts_like_the_preview(client: TestClient, world: World) -> None:
    """A note with a line break is one line of the file, as in the preview's numbers (a
    spreadsheet's rows), and a blank line counts too: the bad quote is on line 4."""
    good = _lines_csv(f'{_at(9)},{_at(10)},"two\nlines"', "", f"{_at(13)},{_at(14)},")
    r = _upload(client, world, good, dry_run=True)
    assert [x["line"] for x in r.json()["rows"]] == [2, 4]
    bad = _lines_csv(f'{_at(9)},{_at(10)},"two\nlines"', "", f'{_at(13)},{_at(14)},"oops')
    _assert_bad_quote(_upload(client, world, bad, dry_run=True), line=4)


def test_a_quote_never_closed_in_a_long_file_names_its_line(
    client: TestClient, world: World
) -> None:
    """The csv module gives up on a cell over 128 KB before it reaches the end of the file;
    with a quote opened, that is the same unclosed quote, not an unreadable file."""
    data = _lines_csv(f'{_at(9)},{_at(10)},"woke twice', *[f"{_at(13)},{_at(14)},x"] * 3000)
    assert len(data) < tuning.IMPORT_MAX_BYTES
    _assert_bad_quote(_upload(client, world, data, dry_run=True), line=2)


def test_quotes_the_csv_way_are_still_read(client: TestClient, world: World) -> None:
    """A quoted note with a line break (notes are a text box), doubled quotes, and a quote in
    the middle of an unquoted cell are all fine."""
    data = _lines_csv(
        f'{_at(9)},{_at(10)},"woke twice\r\nthen slept"',
        f'{_at(13)},{_at(14)},"say ""hi"""',
        f'{_at(16)},{_at(17)},slept 5" away',
    )
    r = _upload(client, world, data, dry_run=True)
    assert r.status_code == 200, r.text
    rows = r.json()["rows"]
    assert [x["status"] for x in rows] == ["new", "new", "new"]
    assert [x["notes"] for x in rows] == ["woke twice\r\nthen slept", 'say "hi"', 'slept 5" away']


def test_an_export_with_line_breaks_and_quotes_in_notes_uploads_back(
    client: TestClient, world: World
) -> None:
    for hours, note in ((9, "woke twice\nthen slept"), (13, 'say "hi"\n"again"')):
        start = DAY + timedelta(hours=hours)
        r = client.post(
            f"/api/babies/{world.baby_id}/sleep",
            json={
                "start_at": start.isoformat(),
                "end_at": (start + timedelta(hours=1)).isoformat(),
                "notes": note,
            },
            headers=world.mom,
        )
        assert r.status_code == 201, r.text
    exported = client.get(f"/api/babies/{world.baby_id}/sleep/export.csv", headers=world.mom)
    r = _upload(client, world, exported.content, dry_run=True)
    assert r.status_code == 200, r.text
    assert [x["status"] for x in r.json()["rows"]] == ["duplicate", "duplicate"]


# ---------- size: exactly the limit, and refused before the body is read (#247) ----------


def _padded(size: int) -> bytes:
    """A valid CSV of exactly ``size`` bytes: one sleep, then blank lines (skipped)."""
    data = _lines_csv(f"{_at(9)},{_at(10)},")
    return data + b"\n" * (size - len(data))


def test_a_file_of_exactly_the_limit_is_accepted(client: TestClient, world: World) -> None:
    r = _upload(client, world, _padded(tuning.IMPORT_MAX_BYTES), dry_run=True)
    assert r.status_code == 200, r.text
    assert r.json()["added"] == 1
    r = _upload(client, world, _padded(tuning.IMPORT_MAX_BYTES + 1), dry_run=True)
    assert r.status_code == 422
    assert r.json()["detail"] == [
        {"loc": ["file"], "type": "too_big", "msg": sleep_import.TOO_BIG, "ctx": None}
    ]


@pytest.mark.parametrize(
    ("content_length", "refused"),
    [
        (None, False),  # sent in chunks: today's check after it is received
        ("", False),
        ("junk", False),  # the server refuses that itself
        ("-5", False),
        ("{limit}", False),  # the early limit: the file's limit plus the wrapping
        ("{over}", True),
        ("5000000", True),
    ],
)
def test_the_early_check_reads_only_the_declared_length(
    content_length: str | None, refused: bool
) -> None:
    limit = tuning.IMPORT_MAX_BYTES + tuning.IMPORT_MULTIPART_ALLOWANCE_BYTES
    if content_length:
        content_length = content_length.format(limit=limit, over=limit + 1)
    assert sleep_import.declared_too_big(content_length) is refused


def test_the_allowance_fits_a_file_of_the_limit_with_a_long_name(
    client: TestClient, world: World
) -> None:
    """The multipart wrapping of a file of exactly the limit, with a long file name, stays
    under the early limit, so only the check after reading decides about such a file."""
    request = client.build_request(
        "POST",
        "/import",
        files={"file": ("x" * 255 + ".csv", _padded(tuning.IMPORT_MAX_BYTES), "text/csv")},
    )
    assert not sleep_import.declared_too_big(request.headers["content-length"])


def _asgi_post(app: Any, path: str, headers: dict[str, str]) -> tuple[int, Any, int]:
    """POST ``path`` to ``app`` straight through ASGI with these headers and a body that is
    never sent: (status, JSON answer, how many times the app asked for the body)."""
    asked = 0
    messages: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        nonlocal asked
        asked += 1
        await asyncio.sleep(3600)  # the body never comes: a route that waits for it hangs
        raise AssertionError("unreachable")

    async def send(message: dict[str, Any]) -> None:
        messages.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"dry_run=true",
        "root_path": "",
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
        "client": ("127.0.0.1", 1234),
        "server": ("testserver", 80),
    }
    asyncio.run(asyncio.wait_for(app(scope, receive, send), timeout=5))
    start = next(m for m in messages if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")
    return start["status"], json.loads(body), asked


@pytest.mark.parametrize("who", ["mom", "consultant", "stranger", "nobody"])
def test_an_upload_declared_too_big_is_refused_without_reading_it(
    client: TestClient, world: World, who: str
) -> None:
    """Refused from the Content-Length header alone: the body is never asked for (the fake
    one never comes, so reading it would hang until the timeout). Before the access check
    too, so anyone gets "too big"; it says nothing about the baby."""
    headers = {
        "content-type": "multipart/form-data; boundary=x",
        "content-length": "5000000",
        **({} if who == "nobody" else getattr(world, who)),
    }
    status, answer, asked = _asgi_post(
        client.app, f"/api/babies/{world.baby_id}/sleep/import", headers
    )
    assert status == 422
    assert answer == {
        "detail": [{"loc": ["file"], "type": "too_big", "msg": sleep_import.TOO_BIG, "ctx": None}]
    }
    assert asked == 0


def test_only_the_import_route_has_the_early_limit() -> None:
    from baby_sleep.routers.sleep import ImportSizeLimitRoute  # here: a new name (#247)

    routes = served_api_routes(create_app())
    limited = [path for path, r in routes if isinstance(r, ImportSizeLimitRoute)]
    assert limited == ["/api/babies/{baby_id}/sleep/import"]
