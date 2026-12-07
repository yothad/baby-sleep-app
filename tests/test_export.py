"""Excel export of the sleep log."""

import io
from datetime import datetime, timedelta

from openpyxl import load_workbook


def _add(client, world, start, end, notes=None):
    body = {"start_at": start, "end_at": end, "notes": notes}
    r = client.post(f"/api/babies/{world.baby_id}/sleep", json=body, headers=world.mom)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _export(client, world, headers):
    return client.get(f"/api/babies/{world.baby_id}/sleep/export.xlsx", headers=headers)


def test_export_contents(client, world):
    # 23:30 UTC = 01:30 next day in Israel (winter, UTC+2): local dates must be used.
    night = _add(
        client, world, "2026-10-31T23:30:00+00:00", "2026-11-01T05:00:00+00:00", "woke once"
    )
    _add(client, world, "2026-11-01T08:00:00+00:00", "2026-11-01T09:30:00+00:00")
    client.post(
        f"/api/babies/{world.baby_id}/comments",
        json={"body": "Great night", "sleep_session_id": night},
        headers=world.consultant,
    )
    client.post(
        f"/api/babies/{world.baby_id}/comments", json={"body": "General"}, headers=world.dad
    )

    r = _export(client, world, world.mom)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert 'filename="Gili-sleep-log-' in r.headers["content-disposition"]

    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["Sleep log", "Daily totals", "Comments"]

    log = list(wb["Sleep log"].iter_rows(values_only=True))
    assert log[0][:6] == (
        "Sleep day",
        "Night or nap",
        "Fell asleep",
        "Woke up",
        "Duration",
        "Minutes",
    )
    first = log[1]
    # 01:30 local belongs to the night of 31 Oct (the sleep day, #14).
    assert first[0] == datetime(2026, 10, 31) and first[1] == "night"
    assert first[2] == datetime(2026, 11, 1, 1, 30)  # Israel local time, no tz
    assert first[3] == datetime(2026, 11, 1, 7, 0)
    assert first[5] == 330
    assert first[4] == timedelta(minutes=330)  # shown as 5:30 in Excel
    assert first[7] == "woke once" and first[8] == "mom" and first[9] == 1
    assert log[2][0] == datetime(2026, 11, 1) and log[2][1] == "nap"
    assert len(log) == 3

    totals = list(wb["Daily totals"].iter_rows(values_only=True))
    # Per sleep day: the 01:30 night sleep counts for 31 Oct, the nap for 1 Nov.
    assert [(t[0], t[1], t[5]) for t in totals[1:]] == [
        (datetime(2026, 10, 31), 1, 330.0),
        (datetime(2026, 11, 1), 1, 90.0),
    ]

    comments = list(wb["Comments"].iter_rows(values_only=True))
    assert [(c[1], c[3]) for c in comments[1:]] == [
        ("consultant", "Great night"),
        ("dad", "General"),
    ]
    assert comments[2][2] == "general note"


def test_export_ongoing_sleep_and_empty_log(client, world):
    r = _export(client, world, world.mom)
    wb = load_workbook(io.BytesIO(r.content))
    assert wb["Sleep log"].max_row == 1  # headers only
    client.post(f"/api/babies/{world.baby_id}/sleep/start", headers=world.mom)
    wb = load_workbook(io.BytesIO(_export(client, world, world.mom).content))
    row = next(wb["Sleep log"].iter_rows(min_row=2, values_only=True))
    assert row[3] == "still asleep" and row[5] is None


def test_export_access(client, world):
    assert _export(client, world, world.consultant).status_code == 200
    assert _export(client, world, world.stranger).status_code == 404
    assert client.get(f"/api/babies/{world.baby_id}/sleep/export.xlsx").status_code == 401


def test_export_has_where_and_how_columns(client, world):
    """The two tags of #21 are the last columns of the sleep sheet; empty when not said."""
    body = {
        "start_at": "2026-11-01T08:00:00+00:00",
        "end_at": "2026-11-01T09:30:00+00:00",
        "fell_asleep_where": "stroller",
        "fell_asleep_how": "on_their_own",
    }
    r = client.post(f"/api/babies/{world.baby_id}/sleep", json=body, headers=world.mom)
    assert r.status_code == 201, r.text
    _add(client, world, "2026-11-01T12:00:00+00:00", "2026-11-01T13:00:00+00:00")

    wb = load_workbook(io.BytesIO(_export(client, world, world.consultant).content))
    log = list(wb["Sleep log"].iter_rows(values_only=True))
    assert log[0][-2:] == ("Fell asleep where", "Fell asleep how")
    # Existing columns keep their places (Notes is still the 8th).
    assert log[0][7] == "Notes"
    assert log[1][-2:] == ("stroller", "on their own")
    assert log[2][-2:] == (None, None)
