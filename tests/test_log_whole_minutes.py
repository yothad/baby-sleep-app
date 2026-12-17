"""Each log row's ``whole_minutes`` (#92): the sleep's length rounded to whole minutes by
the one sleepstats rule (``Interval.minutes``), so adding a sleep day's rows gives exactly
the day's totals in ``/stats`` ``daily`` and the Excel "Daily totals" sheet.

The bug: the log added the exact minutes and rounded the sum once, the stats round each
sleep first, so a day with several naps was 1-2 minutes off. The example below is the
issue's own (28 Nov): naps of 61.8 + 61.4 + 47.7 + 54.5 + 64.1 min = 289.5, which the log
showed as 290; per sleep it is 62 + 61 + 48 + 54 + 64 = 289, as the dashboard shows.
"""

from collections import defaultdict
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from tests.conftest import ClockAt

IL = ZoneInfo("Asia/Jerusalem")


def at(d: str, hms: str) -> datetime:
    """A clock time in Israel -> UTC. On 25 Oct 2026 Israel's clocks go back an hour."""
    return datetime.fromisoformat(f"{d}T{hms}").replace(tzinfo=IL).astimezone(UTC)


def _add(client, world, start: datetime, end: datetime | None = None) -> None:  # type: ignore[no-untyped-def]
    base = f"/api/babies/{world.baby_id}/sleep"
    if end is None:
        r = client.post(f"{base}/start", json={"at": start.isoformat()}, headers=world.mom)
    else:
        body = {"start_at": start.isoformat(), "end_at": end.isoformat()}
        r = client.post(base, json=body, headers=world.mom)
    assert r.status_code == 201, r.text


def _log(client, world, who: str = "mom") -> list[dict]:  # type: ignore[no-untyped-def]
    r = client.get(
        f"/api/babies/{world.baby_id}/sleep", params={"limit": 500}, headers=getattr(world, who)
    )
    assert r.status_code == 200, r.text
    return r.json()


# The issue's naps (sleep day 26 Oct): 61.8, 61.4, 47.7, 54.5 and 64.1 minutes.
ISSUE_NAPS = [
    ("08:00:00", "09:01:48"),  # 61.8 -> 62
    ("10:30:00", "11:31:24"),  # 61.4 -> 61
    ("13:00:00", "13:47:42"),  # 47.7 -> 48
    ("15:00:00", "15:54:30"),  # 54.5 -> 54 (half to even, like Python's round)
    ("17:00:00", "18:04:06"),  # 64.1 -> 64
]


def _seed(client, world) -> None:  # type: ignore[no-untyped-def]
    """Four nights and three days of naps, 23-27 Oct 2026, with lengths whose seconds round
    up, down and on a half minute; nights that cross midnight and 07:00; and the night of
    24 Oct, when the clocks go back (a 19:00-06:00 night is 12 real hours)."""
    # Nights. 23 Oct: 29 s past the minute (rounds down), ends after 07:00 (rule 4).
    _add(client, world, at("2026-10-23", "19:10:00"), at("2026-10-24", "02:00:29"))
    _add(client, world, at("2026-10-24", "02:20:00"), at("2026-10-24", "07:05:31"))
    # 24 Oct, the clock-change night: 31 s (rounds up), and 30 s on a half minute.
    _add(client, world, at("2026-10-24", "19:00:00"), at("2026-10-25", "03:00:31"))
    _add(client, world, at("2026-10-25", "03:15:00"), at("2026-10-25", "06:00:30"))
    # 25 and 26 Oct: crossing midnight in one stretch.
    _add(client, world, at("2026-10-25", "19:30:00"), at("2026-10-26", "06:30:29"))
    _add(client, world, at("2026-10-26", "19:20:00"), at("2026-10-27", "06:40:31"))
    _add(client, world, at("2026-10-27", "19:00:00"), at("2026-10-28", "06:15:00"))
    # Naps of 24 and 25 Oct, each with seconds.
    _add(client, world, at("2026-10-24", "09:00:00"), at("2026-10-24", "10:30:29"))
    _add(client, world, at("2026-10-24", "13:00:00"), at("2026-10-24", "14:15:31"))
    _add(client, world, at("2026-10-25", "09:00:00"), at("2026-10-25", "09:45:30"))
    _add(client, world, at("2026-10-25", "12:00:00"), at("2026-10-25", "13:30:31"))
    _add(client, world, at("2026-10-25", "16:00:00"), at("2026-10-25", "16:30:29"))
    for a, b in ISSUE_NAPS:
        _add(client, world, at("2026-10-26", a), at("2026-10-26", b))


def test_whole_minutes_add_up_to_the_stats_daily_totals(client, world, clock_at: ClockAt) -> None:  # type: ignore[no-untyped-def]
    clock_at(at("2026-10-28", "12:00:00"))
    _seed(client, world)
    rows = _log(client, world)

    # Each row: its own length rounded to whole minutes, half to even.
    for row in rows:
        seconds = (
            datetime.fromisoformat(row["end_at"]) - datetime.fromisoformat(row["start_at"])
        ).total_seconds()
        assert row["whole_minutes"] == round(seconds / 60), row
    issue_day = sorted(
        (r for r in rows if r["sleep_day"] == "2026-10-26" and not r["night"]),
        key=lambda r: r["start_at"],
    )
    assert [r["whole_minutes"] for r in issue_day] == [62, 61, 48, 54, 64]
    assert sum(r["whole_minutes"] for r in issue_day) == 289
    # The old way (exact minutes, rounded once) gives 290: the bug this field fixes.
    assert round(sum(r["duration_minutes"] for r in issue_day)) == 290

    naps: dict[str, int] = defaultdict(int)
    night: dict[str, int] = defaultdict(int)
    for row in rows:
        (night if row["night"] else naps)[row["sleep_day"]] += row["whole_minutes"]

    r = client.get(f"/api/babies/{world.baby_id}/stats", params={"days": 30}, headers=world.mom)
    assert r.status_code == 200, r.text
    complete = [d for d in r.json()["daily"] if d["complete"]]
    assert [d["date"] for d in complete] == ["2026-10-24", "2026-10-25", "2026-10-26", "2026-10-27"]
    for d in complete:
        assert naps[d["date"]] == d["nap_min_total"], d["date"]
        assert night[d["date"]] == d["night_sleep_min"], d["date"]
    assert next(d for d in complete if d["date"] == "2026-10-26")["nap_min_total"] == 289
    # The clock-change night: 19:00-03:00:31 on the clock is 9 h 0 min 31 s of real time (the
    # clocks went back an hour) -> 541; 03:15-06:00:30 is 165.5 -> 166 (half to even).
    assert night["2026-10-24"] == 541 + 166


def test_open_sleep_has_no_whole_minutes(client, world, clock_at: ClockAt) -> None:  # type: ignore[no-untyped-def]
    clock_at(at("2026-10-28", "12:00:00"))
    _add(client, world, at("2026-10-27", "19:00:00"), at("2026-10-28", "06:15:00"))
    _add(client, world, at("2026-10-28", "11:40:00"))
    open_row, night_row = _log(client, world)
    assert open_row["end_at"] is None
    assert open_row["whole_minutes"] is None
    assert night_row["whole_minutes"] == 11 * 60 + 15
    # A consultant reads the same rows.
    assert [r["whole_minutes"] for r in _log(client, world, "consultant")] == [None, 675]
