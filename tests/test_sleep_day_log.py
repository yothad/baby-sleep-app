"""The log groups sleeps by sleep day (#14), using ``sleepstats`` (SLEEP_METRICS §1).

A sleep day D = the naps of D (07:00-19:00) + the night that starts on the evening of D.
A sleep that starts before 07:00 belongs to the previous evening's night, unless it is an
early-morning nap (rule 4a), which belongs to its own calendar day. These tests
check ``label_sleeps`` (the one place that labels a sleep with its day and night/nap) on
hand-worked examples, and that the log endpoint and the Excel export expose it.
"""

import io
import random
import uuid
from collections import defaultdict
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from openpyxl import load_workbook

from baby_sleep.models import Baby
from baby_sleep.sleepstats.daily import Interval, SleepLabel, compute_daily, label_sleeps
from baby_sleep.sleepstats.fake import Profile, generate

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
    # Rule 4: up at 05:45, asleep again 06:30-06:55 (45 min awake, under rule 4a's 60) ->
    # still the night of 9 Nov. A sleep starting at 07:00 exactly is the first nap of 10 Nov.
    log = [
        iv(IL, "2026-11-09", "19:00", "2026-11-10", "05:45"),
        iv(IL, "2026-11-10", "06:30", "2026-11-10", "06:55"),
        iv(IL, "2026-11-10", "07:00", "2026-11-10", "07:40"),
    ]
    assert labels(log, IL) == [
        ("2026-11-09", "night"),
        ("2026-11-09", "night"),
        ("2026-11-10", "nap"),
    ]


def test_early_morning_nap_is_a_nap_of_its_own_calendar_day() -> None:
    # Rule 4a (Yotam, 6 Dec): up at 04:48, asleep 06:20-06:50 (92 min awake) -> the first
    # nap of 11 Nov, not part of the night of 10 Nov. So the log shows it under 11 Nov,
    # without the "part of Tue's night" hint (that hint is for night sleeps only).
    log = [
        iv(IL, "2026-11-10", "19:00", "2026-11-11", "04:48"),
        iv(IL, "2026-11-11", "06:20", "2026-11-11", "06:50"),
        iv(IL, "2026-11-11", "09:30", "2026-11-11", "10:30"),
        iv(IL, "2026-11-11", "19:00", "2026-11-12", "06:00"),
    ]
    assert labels(log, IL) == [
        ("2026-11-10", "night"),
        ("2026-11-11", "nap"),
        ("2026-11-11", "nap"),
        ("2026-11-11", "night"),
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
        iv(lon, "2026-10-24", "19:00", "2026-10-25", "06:00"),  # night spans the change
        iv(lon, "2026-10-25", "06:40", "2026-10-25", "06:59"),  # before 07:00, 40 min: night
        iv(lon, "2026-10-25", "07:00", "2026-10-25", "08:00"),  # 07:00: first nap
    ]
    assert labels(autumn, lon) == [
        ("2026-10-24", "night"),
        ("2026-10-24", "night"),
        ("2026-10-25", "nap"),
    ]
    spring = [
        iv(lon, "2026-03-28", "19:30", "2026-03-29", "06:10"),
        iv(lon, "2026-03-29", "06:50", "2026-03-29", "07:30"),
        iv(lon, "2026-03-29", "09:00", "2026-03-29", "10:00"),
    ]
    assert labels(spring, lon) == [
        ("2026-03-28", "night"),
        ("2026-03-28", "night"),
        ("2026-03-29", "nap"),
    ]


def test_early_nap_counts_from_0400_across_a_clock_change() -> None:
    # Rule 4a counts the 60 min in real minutes from the later of the night's end and
    # 04:00 (Yotam, 6 Dec, option b). Clocks change at or before 04:00 in these zones, so
    # the change falls before the count starts and clock and real minutes agree.
    # Europe/London falls back at 02:00 on 25 Oct 2026: night ends 01:30, asleep 06:40 is
    # 160 min from 04:00 -> an early nap of 25 Oct, and the morning wake is still 01:30.
    lon = ZoneInfo("Europe/London")
    autumn = [
        iv(lon, "2026-10-24", "19:00", "2026-10-25", "01:30"),
        iv(lon, "2026-10-25", "06:40", "2026-10-25", "06:59"),
    ]
    assert labels(autumn, lon) == [("2026-10-24", "night"), ("2026-10-25", "nap")]
    row = compute_daily(autumn, lon, date(2026, 10, 25), date(2026, 10, 25))[0]
    assert row.morning_wake == time(1, 30) and row.nap_lengths_min == [19]
    # Europe/Helsinki falls back at 04:00 EEST to 03:00 EET on 25 Oct 2026, so 03:00-03:59
    # happens twice and 04:00 means 04:00 EET. Night ends 03:30 EEST (the first 03:30).
    # Asleep at 04:10 EET: 100 real minutes since the night ended, but only 10 since 04:00
    # -> still night (before option b this was a nap). Asleep at 05:00 EET: 60 -> a nap.
    hel = ZoneInfo("Europe/Helsinki")
    night = iv(hel, "2026-10-24", "19:00", "2026-10-25", "03:30")  # 03:30 EEST
    back = iv(hel, "2026-10-25", "04:10", "2026-10-25", "05:00")  # 04:10 EET
    assert back.start - night.end == timedelta(minutes=100)
    assert labels([night, back], hel) == [("2026-10-24", "night"), ("2026-10-24", "night")]
    nap = iv(hel, "2026-10-25", "05:00", "2026-10-25", "05:40")
    assert labels([night, nap], hel) == [("2026-10-24", "night"), ("2026-10-25", "nap")]
    nap_59 = iv(hel, "2026-10-25", "04:59", "2026-10-25", "05:40")
    assert labels([night, nap_59], hel) == [("2026-10-24", "night"), ("2026-10-24", "night")]


def test_label_is_a_value_object() -> None:
    assert SleepLabel(date(2026, 11, 9), True) == SleepLabel(date(2026, 11, 9), True)


# ---------- the labels and the daily stats always agree ----------
# Note: these can't catch a wrong label (the daily stats are built from the same labels),
# only code that goes around the labels; the hand-worked examples above check the labels.


def assert_labels_match_daily_stats(log: list[Interval], tz: ZoneInfo) -> int:
    """For every sleep day, the night and nap minutes of the labelled sleeps equal the
    daily stats' ``night_sleep_min`` and ``nap_min_total``. Returns the days checked.

    Not an independent check of the labels: ``compute_daily`` is built from
    ``label_sleeps``, so a wrong label would show up on both sides. It catches code that
    bypasses the labels (e.g. a separate day rule put back into ``compute_daily``); the
    hand-worked label tests and ``test_sleepstats.py`` check the labels themselves."""
    got = label_sleeps(log, tz)
    night: dict[date, int] = defaultdict(int)
    nap: dict[date, int] = defaultdict(int)
    for s, lab in got.items():
        (night if lab.night else nap)[lab.sleep_day] += s.minutes
    days = sorted({lab.sleep_day for lab in got.values()})
    rows = {r.date: r for r in compute_daily(log, tz, days[0], days[-1])}
    for d in days:
        assert d in rows, d
        assert (rows[d].night_sleep_min or 0, rows[d].nap_min_total) == (night[d], nap[d]), d
    return len(days)


def test_labels_match_daily_stats_on_hand_built_days() -> None:
    lon = ZoneInfo("Europe/London")
    log = [
        iv(lon, "2026-10-23", "19:00", "2026-10-24", "02:00"),
        iv(lon, "2026-10-24", "02:30", "2026-10-24", "06:20"),  # 02:30 waking
        iv(lon, "2026-10-24", "06:40", "2026-10-24", "07:30"),  # early sleep before 07:00
        iv(lon, "2026-10-24", "10:00", "2026-10-24", "11:00"),
        iv(lon, "2026-10-24", "17:00", "2026-10-24", "17:30"),  # chained catnaps -> night
        iv(lon, "2026-10-24", "17:50", "2026-10-24", "18:30"),
        iv(lon, "2026-10-24", "19:00", "2026-10-25", "01:30"),  # DST night (clocks go back)
        iv(lon, "2026-10-25", "01:45", "2026-10-25", "06:30"),
        iv(lon, "2026-10-25", "09:00", "2026-10-25", "10:30"),
        iv(lon, "2026-10-25", "17:15", "2026-10-25", "17:45"),  # catnap, bed > 30 min later
        iv(lon, "2026-10-25", "19:30", "2026-10-26", "04:45"),
        iv(lon, "2026-10-26", "06:15", "2026-10-26", "06:50"),  # early-morning nap (4a)
        iv(lon, "2026-10-26", "10:00", "2026-10-26", "11:00"),
        iv(lon, "2026-10-26", "19:00", "2026-10-27", "06:30"),
    ]
    got = label_sleeps(log, lon)
    assert got[log[12]] == SleepLabel(date(2026, 10, 26), night=False)
    assert assert_labels_match_daily_stats(log, lon) == 4


def test_labels_match_daily_stats_on_synthetic_babies() -> None:
    for i, profile in enumerate(Profile):
        sleeps = generate(date(2026, 10, 1), 30, 7.0, IL, profile, seed=i)
        log = [Interval(s.start, s.end) for s in sleeps]
        assert assert_labels_match_daily_stats(log, IL) >= 30


def test_labels_match_daily_stats_on_random_logs_with_evening_catnaps() -> None:
    rng = random.Random(14)  # noqa: S311 - a seeded fuzz, not security
    for _ in range(200):
        t = at(IL, "2026-11-01", "17:00")
        log: list[Interval] = []
        for _ in range(40):
            t += timedelta(minutes=rng.randint(10, 300))
            # Every few sleeps, jump to a 17:00-19:00 start so rule 3 is exercised often.
            if rng.random() < 0.2:
                local = t.astimezone(IL)
                t = at(
                    IL, local.date().isoformat(), f"{rng.randint(17, 18)}:{rng.randint(0, 59):02d}"
                )
                t = max(t, log[-1].end + timedelta(minutes=5)) if log else t
            end = t + timedelta(minutes=rng.randint(10, 400))
            log.append(Interval(t, end))
            t = end
        assert_labels_match_daily_stats(log, IL)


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


def _log(client, world, who: str = "mom") -> list[dict[str, Any]]:
    since = (datetime.now(UTC) - timedelta(days=30)).isoformat()
    r = client.get(
        f"/api/babies/{world.baby_id}/sleep",
        params={"since": since, "limit": 500},
        headers=getattr(world, who),
    )
    assert r.status_code == 200, r.text
    rows: list[dict[str, Any]] = r.json()
    return rows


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


def test_log_page_cut_by_until_still_sees_chained_catnaps(client, world) -> None:
    # Rule 3 chains: 17:00 is night only because 17:50 is, and 17:50 only because bed is
    # at 19:00. A page that ends before 17:50 (``until``) must still label 17:00 night.
    d = (datetime.now(IL) - timedelta(days=3)).date()
    _add(client, world, at(IL, f"{d}", "17:00"), at(IL, f"{d}", "17:30"))
    _add(client, world, at(IL, f"{d}", "17:50"), at(IL, f"{d}", "18:30"))
    _add(client, world, at(IL, f"{d}", "19:00"), at(IL, f"{d + timedelta(days=1)}", "06:00"))
    full = {r["start_at"]: r["night"] for r in _log(client, world)}
    assert list(full.values()) == [True, True, True]
    for cut in ("17:45", "18:45"):  # pages holding one and two of the catnaps
        r = client.get(
            f"/api/babies/{world.baby_id}/sleep",
            params={"until": at(IL, f"{d}", cut).isoformat()},
            headers=world.mom,
        )
        assert r.status_code == 200, r.text
        page = r.json()
        assert page and all(row["night"] for row in page), (cut, page)
        assert all(row["sleep_day"] == f"{d}" for row in page)


def test_log_page_cut_by_until_or_limit_keeps_an_early_nap_a_nap(client, world) -> None:
    # Rule 4a: the 06:20 sleep is a nap only because the night ended at 04:48 (92 min
    # before). A page whose oldest row is that nap must still read the night before it.
    d0 = (datetime.now(IL) - timedelta(days=3)).date()
    d1 = d0 + timedelta(days=1)
    _add(client, world, at(IL, f"{d0}", "19:00"), at(IL, f"{d1}", "04:48"))
    _add(client, world, at(IL, f"{d1}", "06:20"), at(IL, f"{d1}", "06:50"))
    _add(client, world, at(IL, f"{d1}", "09:00"), at(IL, f"{d1}", "10:00"))
    full = [(r["sleep_day"], r["night"]) for r in _log(client, world)]
    assert full == [(f"{d1}", False), (f"{d1}", False), (f"{d0}", True)]
    pages = [
        {"limit": 2},  # 09:00 and the early nap
        {"until": at(IL, f"{d1}", "06:30").isoformat(), "limit": 1},  # the early nap only
    ]
    for params in pages:
        r = client.get(f"/api/babies/{world.baby_id}/sleep", params=params, headers=world.mom)
        assert r.status_code == 200, r.text
        page = r.json()
        assert page[-1]["start_at"].startswith(at(IL, f"{d1}", "06:20").isoformat()[:16])
        assert all((row["sleep_day"], row["night"]) == (f"{d1}", False) for row in page), page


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


def test_export_minutes_are_rounded_per_sleep_like_the_daily_stats(client, world) -> None:
    # 10 min 40 s + 10 min 40 s: the daily stats count 11 + 11 = 22 whole minutes, not 21.3.
    night = Interval(at(IL, "2026-11-01", "19:00:00"), at(IL, "2026-11-02", "06:00:00"))
    naps = [
        Interval(at(IL, "2026-11-02", "09:00:00"), at(IL, "2026-11-02", "09:10:40")),
        Interval(at(IL, "2026-11-02", "12:00:00"), at(IL, "2026-11-02", "12:10:40")),
    ]
    for s in [night, *naps]:
        _add(client, world, s.start, s.end)
    (row,) = [r for r in compute_daily([night, *naps], IL, date(2026, 11, 2), date(2026, 11, 2))]
    r = client.get(f"/api/babies/{world.baby_id}/sleep/export.xlsx", headers=world.mom)
    totals = list(load_workbook(io.BytesIO(r.content))["Daily totals"].iter_rows(values_only=True))
    nov2 = next(t for t in totals[1:] if t[0].date() == date(2026, 11, 2))
    assert nov2[2] == row.nap_min_total == 22
