"""The log groups sleeps by sleep day (#14), using ``sleepstats`` (SLEEP_METRICS §1).

A sleep day D = the naps of D (07:00-19:00) + the night that starts on the evening of D.
A sleep that starts before 07:00 belongs to the previous evening's night. These tests
check ``label_sleeps`` (the one place that labels a sleep with its day and night/nap) on
hand-worked examples, and that the log endpoint and the Excel export expose it.
"""

import io
import uuid
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from openpyxl import load_workbook

from baby_sleep.models import Baby
from baby_sleep.sleepstats.daily import Interval, SleepLabel, label_sleeps

IL = ZoneInfo("Asia/Jerusalem")


def at(tz: ZoneInfo, d: str, hm: str) -> datetime:
    """A local clock time in ``tz`` -> UTC."""
    return datetime.fromisoformat(f"{d}T{hm}").replace(tzinfo=tz).astimezone(UTC)


def iv(tz: ZoneInfo, d1: str, a: str, d2: str, b: str) -> Interval:
    return Interval(at(tz, d1, a), at(tz, d2, b))


def labels(log: list[Interval], tz: ZoneInfo) -> list[tuple[str, str]]:
    """(sleep day, "night" or "nap") for each sleep, in log order."""
    got = label_sleeps(log, tz)
    return [(got[s].sleep_day.isoformat(), "night" if got[s].night else "nap") for s in log]


def test_night_crossing_midnight_and_a_0230_waking_belong_to_the_evening_before() -> None:
    log = [
        iv(IL, "2026-11-09", "19:30", "2026-11-10", "01:50"),  # crosses midnight
        iv(IL, "2026-11-10", "02:30", "2026-11-10", "06:30"),  # back to sleep at 02:30
        iv(IL, "2026-11-10", "09:00", "2026-11-10", "10:15"),  # nap
        iv(IL, "2026-11-10", "13:00", "2026-11-10", "14:30"),  # nap
        iv(IL, "2026-11-10", "19:15", "2026-11-11", "06:45"),  # next night
    ]
    assert labels(log, IL) == [
        ("2026-11-09", "night"),
        ("2026-11-09", "night"),
        ("2026-11-10", "nap"),
        ("2026-11-10", "nap"),
        ("2026-11-10", "night"),
    ]


def test_early_sleep_before_0700_is_the_previous_night_and_0700_starts_the_day() -> None:
    # Rule 4: up at 05:15, asleep again 06:30-07:40 -> still the night of 9 Nov. A sleep
    # starting at 07:00 exactly is the first nap of 10 Nov.
    log = [
        iv(IL, "2026-11-09", "19:00", "2026-11-10", "05:15"),
        iv(IL, "2026-11-10", "06:30", "2026-11-10", "06:55"),
        iv(IL, "2026-11-10", "07:00", "2026-11-10", "07:40"),
    ]
    assert labels(log, IL) == [
        ("2026-11-09", "night"),
        ("2026-11-09", "night"),
        ("2026-11-10", "nap"),
    ]


def test_late_catnap_is_a_nap_of_its_day_unless_it_links_to_the_night() -> None:
    log = [
        iv(IL, "2026-11-10", "17:15", "2026-11-10", "17:45"),  # gap to bed > 30 min: nap
        iv(IL, "2026-11-10", "19:30", "2026-11-11", "06:00"),
        iv(IL, "2026-11-11", "18:00", "2026-11-11", "18:50"),  # bed by 19:20: night
        iv(IL, "2026-11-11", "19:15", "2026-11-12", "06:00"),
    ]
    assert labels(log, IL) == [
        ("2026-11-10", "nap"),
        ("2026-11-10", "night"),
        ("2026-11-11", "night"),
        ("2026-11-11", "night"),
    ]


def test_the_babys_timezone_decides_the_day_not_utc() -> None:
    # 00:30-06:00 in New York is 05:30-11:00 UTC: by UTC it would look like a morning
    # nap of 12 Nov; in the baby's zone it is part of the night of 11 Nov.
    ny = ZoneInfo("America/New_York")
    log = [
        iv(ny, "2026-11-11", "20:00", "2026-11-12", "00:10"),
        iv(ny, "2026-11-12", "00:30", "2026-11-12", "06:00"),
        iv(ny, "2026-11-12", "07:30", "2026-11-12", "08:30"),
    ]
    assert labels(log, ny) == [
        ("2026-11-11", "night"),
        ("2026-11-11", "night"),
        ("2026-11-12", "nap"),
    ]
    # The same instants read in Israel (7 hours ahead) give different answers: the
    # 00:30 New York sleep starts at 07:30 there, so it would be a nap of 12 Nov.
    assert labels(log, IL) == [
        ("2026-11-11", "night"),  # 03:00-07:10 Israel time
        ("2026-11-12", "nap"),  # 07:30-13:00
        ("2026-11-12", "nap"),
    ]


def test_dst_days_use_the_clock_time_cut() -> None:
    # Europe/London: clocks go back at 02:00 on 25 Oct 2026 and forward at 01:00 on
    # 29 Mar 2026. The 07:00 cut is clock time on both days (rule 8).
    lon = ZoneInfo("Europe/London")
    autumn = [
        iv(lon, "2026-10-24", "19:00", "2026-10-25", "01:30"),  # night spans the change
        iv(lon, "2026-10-25", "06:40", "2026-10-25", "06:59"),  # before 07:00: night
        iv(lon, "2026-10-25", "07:00", "2026-10-25", "08:00"),  # 07:00: first nap
    ]
    assert labels(autumn, lon) == [
        ("2026-10-24", "night"),
        ("2026-10-24", "night"),
        ("2026-10-25", "nap"),
    ]
    spring = [
        iv(lon, "2026-03-28", "19:30", "2026-03-29", "03:30"),
        iv(lon, "2026-03-29", "06:50", "2026-03-29", "07:30"),
        iv(lon, "2026-03-29", "09:00", "2026-03-29", "10:00"),
    ]
    assert labels(spring, lon) == [
        ("2026-03-28", "night"),
        ("2026-03-28", "night"),
        ("2026-03-29", "nap"),
    ]


def test_label_is_a_value_object() -> None:
    assert SleepLabel(date(2026, 11, 9), True) == SleepLabel(date(2026, 11, 9), True)


# ---------- the log endpoint ----------


def _add(client, world, start: datetime, end: datetime | None = None) -> None:
    base = f"/api/babies/{world.baby_id}/sleep"
    if end is None:
        r = client.post(f"{base}/start", json={"at": start.isoformat()}, headers=world.mom)
    else:
        body = {"start_at": start.isoformat(), "end_at": end.isoformat()}
        r = client.post(base, json=body, headers=world.mom)
    assert r.status_code == 201, r.text


def _set_timezone(db_session_factory, world, tz: str) -> None:
    with db_session_factory() as db:
        baby = db.get(Baby, uuid.UUID(world.baby_id))
        assert baby is not None
        baby.timezone = tz
        db.commit()


def _log(client, world, who: str = "mom") -> list[dict]:
    since = (datetime.now(UTC) - timedelta(days=30)).isoformat()
    r = client.get(
        f"/api/babies/{world.baby_id}/sleep",
        params={"since": since, "limit": 500},
        headers=getattr(world, who),
    )
    assert r.status_code == 200, r.text
    return r.json()


def test_log_gives_each_sleep_its_sleep_day_and_night_or_nap(client, world) -> None:
    d0 = (datetime.now(IL) - timedelta(days=3)).date()
    d1 = d0 + timedelta(days=1)
    _add(client, world, at(IL, f"{d0}", "19:30"), at(IL, f"{d1}", "02:00"))
    _add(client, world, at(IL, f"{d1}", "02:30"), at(IL, f"{d1}", "06:30"))
    _add(client, world, at(IL, f"{d1}", "09:00"), at(IL, f"{d1}", "10:00"))
    rows = _log(client, world)
    # Newest first, as before.
    assert [(r["sleep_day"], r["night"]) for r in rows] == [
        (f"{d1}", False),
        (f"{d0}", True),
        (f"{d0}", True),
    ]
    # The consultant reads the same labels; outsiders still get 404.
    assert _log(client, world, "consultant") == rows
    r = client.get(f"/api/babies/{world.baby_id}/sleep", headers=world.stranger)
    assert r.status_code == 404


def test_log_uses_the_babys_timezone(client, world, db_session_factory) -> None:
    _set_timezone(db_session_factory, world, "America/New_York")
    ny = ZoneInfo("America/New_York")
    d0 = (datetime.now(ny) - timedelta(days=3)).date()
    d1 = d0 + timedelta(days=1)
    _add(client, world, at(ny, f"{d0}", "20:00"), at(ny, f"{d1}", "00:10"))
    _add(client, world, at(ny, f"{d1}", "00:30"), at(ny, f"{d1}", "06:00"))
    rows = _log(client, world)
    assert [(r["sleep_day"], r["night"]) for r in rows] == [(f"{d0}", True), (f"{d0}", True)]


def test_ongoing_sleep_in_the_night_window_is_night(client, world, db_session_factory) -> None:
    # Rule 9: an open sleep counts as night once it touches the window. Use a zone where
    # it is night right now, so the test passes at any hour.
    now = datetime.now(UTC)
    zone = next(
        z
        for z in (f"Etc/GMT{'+' if h > 0 else '-'}{abs(h)}" if h else "UTC" for h in range(-12, 12))
        if 20 <= now.astimezone(ZoneInfo(z)).hour <= 23
    )
    _set_timezone(db_session_factory, world, zone)
    _add(client, world, now - timedelta(minutes=30))
    (row,) = _log(client, world)
    assert row["end_at"] is None
    assert row["night"] is True
    assert row["sleep_day"] == now.astimezone(ZoneInfo(zone)).date().isoformat()


# ---------- the Excel export ----------


def test_export_daily_totals_are_per_sleep_day(client, world) -> None:
    _add(client, world, at(IL, "2026-11-01", "19:30"), at(IL, "2026-11-02", "02:00"))
    _add(client, world, at(IL, "2026-11-02", "02:30"), at(IL, "2026-11-02", "06:30"))
    _add(client, world, at(IL, "2026-11-02", "09:00"), at(IL, "2026-11-02", "10:00"))
    _add(client, world, at(IL, "2026-11-02", "19:00"), at(IL, "2026-11-03", "06:00"))
    r = client.get(f"/api/babies/{world.baby_id}/sleep/export.xlsx", headers=world.mom)
    wb = load_workbook(io.BytesIO(r.content))

    log = list(wb["Sleep log"].iter_rows(values_only=True))
    assert log[0][:2] == ("Sleep day", "Night or nap")
    assert [(row[0].date().isoformat(), row[1]) for row in log[1:]] == [
        ("2026-11-01", "night"),
        ("2026-11-01", "night"),
        ("2026-11-02", "nap"),
        ("2026-11-02", "night"),
    ]

    totals = list(wb["Daily totals"].iter_rows(values_only=True))
    assert totals[0] == (
        "Sleep day",
        "Sleeps",
        "Naps (minutes)",
        "Night (minutes)",
        "Total sleep",
        "Total minutes",
        "Longest stretch",
    )
    by_day = {row[0].date().isoformat(): row[1:4] + row[5:6] for row in totals[1:]}
    assert by_day == {
        "2026-11-01": (2, 0, 630, 630),  # 6h30 + 4h00, both in the night of 1 Nov
        "2026-11-02": (2, 60, 660, 720),
    }
