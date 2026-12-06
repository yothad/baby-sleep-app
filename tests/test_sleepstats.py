"""Daily sleep stats: day/night separation, wakings, wake windows, windows, timezones."""

from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

from baby_sleep.sleepstats.daily import (
    DailyStats,
    Interval,
    compute_daily,
    find_nights,
    night_settled,
)
from baby_sleep.sleepstats.fake import Profile, generate
from baby_sleep.sleepstats.render import render_windows
from baby_sleep.sleepstats.windows import centers, median_time, summarize, summarize_all

TZ = ZoneInfo("Asia/Jerusalem")


def L(d: str, hm: str) -> datetime:
    """Local Israel time -> UTC."""
    return datetime.fromisoformat(f"{d}T{hm}").replace(tzinfo=TZ).astimezone(UTC)


def iv(d1: str, a: str, d2: str, b: str) -> Interval:
    return Interval(L(d1, a), L(d2, b))


# Nov 9 night, Nov 10 naps + night, Nov 11 morning.
LOG = [
    iv("2026-11-09", "19:30", "2026-11-10", "02:00"),
    iv("2026-11-10", "02:20", "2026-11-10", "06:00"),
    iv("2026-11-10", "08:30", "2026-11-10", "09:45"),  # nap 1
    iv("2026-11-10", "12:45", "2026-11-10", "14:00"),  # nap 2
    iv("2026-11-10", "17:15", "2026-11-10", "17:45"),  # late catnap (gap to bed > 90 min)
    iv("2026-11-10", "20:00", "2026-11-11", "01:00"),
    iv("2026-11-11", "01:30", "2026-11-11", "05:10"),
    iv("2026-11-11", "05:30", "2026-11-11", "06:15"),  # early-morning waking (gap < 60)
]


def test_nights_and_naps_are_separated() -> None:
    nights = find_nights(LOG, TZ)
    assert set(nights) == {date(2026, 11, 9), date(2026, 11, 10)}
    assert len(nights[date(2026, 11, 10)]) == 3  # 20:00-01:00, 01:30-05:10, 05:30-06:15

    rows = {r.date: r for r in compute_daily(LOG, TZ, date(2026, 11, 9), date(2026, 11, 10))}
    d = rows[date(2026, 11, 10)]
    assert d.complete
    assert d.bedtime == time(20, 0) and d.wake_time == time(6, 15)
    assert d.night_wakings == 2 and d.night_awake_min == 30 + 20
    assert d.night_sleep_min == 300 + 220 + 45
    assert d.longest_stretch_min == 300
    assert d.naps_count == 3 and d.nap_lengths_min == [75, 75, 30]
    assert d.morning_wake == time(6, 0)
    # 06:00->08:30, 09:45->12:45, 14:00->17:15, 17:45->20:00
    assert d.wake_windows_min == [150, 180, 195, 135]
    assert d.first_wake_window_min == 150 and d.last_wake_window_min == 135
    assert d.total_sleep_min == d.night_sleep_min + 180
    assert not rows[date(2026, 11, 9)].complete  # no morning wake before it


def test_long_gap_after_morning_ends_the_night() -> None:
    log = [
        iv("2026-11-10", "19:00", "2026-11-11", "05:00"),
        iv("2026-11-11", "06:30", "2026-11-11", "07:15"),  # 90 min later: a nap, not night
    ]
    nights = find_nights(log, TZ)
    assert [s.end for s in nights[date(2026, 11, 10)]] == [L("2026-11-11", "05:00")]


def test_short_evening_sleep_alone_is_a_nap() -> None:
    log = [iv("2026-11-10", "18:00", "2026-11-10", "18:40")]  # 40 min, nothing after
    assert find_nights(log, TZ) == {}


def test_night_after_midnight_belongs_to_the_previous_day() -> None:
    log = [iv("2026-11-11", "00:30", "2026-11-11", "07:00")]
    assert date(2026, 11, 10) in find_nights(log, TZ)


def test_dst_change_does_not_break_durations() -> None:
    # Israel leaves summer time on 2026-10-25 at 02:00 (clocks go back one hour).
    log = [iv("2026-10-24", "20:00", "2026-10-25", "06:00")]
    rows = compute_daily(log, TZ, date(2026, 10, 24), date(2026, 10, 24))
    assert rows[0].night_sleep_min == 11 * 60  # 10 clock hours, 11 real hours


def test_night_settled_waits_for_the_morning_awake_time() -> None:
    rows = compute_daily(LOG, TZ, date(2026, 11, 10), date(2026, 11, 10))
    r = rows[0]  # woke 06:15
    assert not night_settled(r, L("2026-11-11", "06:45"), None, TZ)
    assert night_settled(r, L("2026-11-11", "07:20"), None, TZ)
    # fell asleep again 06:40 (open sleep): the night is still going on
    assert not night_settled(r, L("2026-11-11", "08:00"), L("2026-11-11", "06:40"), TZ)


def test_median_time_wraps_around_midnight() -> None:
    from baby_sleep.sleepstats.windows import BEDTIME_CUT

    assert median_time([time(23, 50), time(0, 10), time(0, 0)], BEDTIME_CUT) == time(0, 0)


def test_windows_use_complete_days_and_per_day_rows() -> None:
    sleeps = generate(date(2026, 10, 1), 40, 7.0, TZ, Profile.EARLY_WAKING, seed=3)
    rows = compute_daily(
        [Interval(s.start, s.end) for s in sleeps], TZ, date(2026, 10, 1), date(2026, 11, 9)
    )
    end = date(2026, 11, 9)
    wins = summarize_all(rows, end)
    assert [w.days for w in wins] == [1, 2, 3, 7, 14, 30]
    assert [len(w.per_day) for w in wins[:3]] == [1, 2, 3] and wins[3].per_day == []
    w7 = wins[3]
    assert w7.complete_days == 7 and w7.wake_median is not None
    assert time(4, 15) <= w7.wake_median <= time(5, 45)  # early-waking profile
    week = [r for r in rows if r.date > date(2026, 11, 2)]
    assert w7.night_sleep_mean_min == round(sum(r.night_sleep_min or 0 for r in week) / 7)
    text = render_windows(wins)
    assert "NIGHT" in text and "DAY" in text and "30d avg" in text
    assert len(text) // 4 < 450  # ~tokens: all six windows stay small


def test_window_with_no_complete_days() -> None:
    w = summarize([], date(2026, 11, 9), 7)
    assert w.complete_days == 0 and w.bedtime_median is None
    assert render_windows([]) == "No completed nights logged yet."


def _row(
    day: int,
    bed: str,
    wake: str,
    sleep: int,
    wakings: int,
    longest: int,
    naps: int,
    nap_total: int,
    complete: bool = True,
) -> DailyStats:
    return DailyStats(
        date=date(2026, 11, day),
        complete=complete,
        bedtime=time.fromisoformat(bed),
        wake_time=time.fromisoformat(wake),
        night_sleep_min=sleep,
        night_wakings=wakings,
        longest_stretch_min=longest,
        naps_count=naps,
        nap_min_total=nap_total,
    )


def test_centers_mean_and_median_hand_worked() -> None:
    """Worked by hand (SLEEP_METRICS §7). Bedtimes in minutes after noon: 710, 730, 450
    -> mean 630 (22:30), median 710 (23:50). Wake times after midnight: 360, 390, 300 ->
    mean 350 (05:50), median 360 (06:00). The incomplete day is ignored."""
    rows = [
        _row(1, "23:50", "06:00", 600, 1, 300, 2, 120),
        _row(2, "00:10", "06:30", 540, 2, 240, 3, 150),
        _row(3, "19:30", "05:00", 690, 4, 400, 2, 60),
        _row(4, "12:00", "12:00", 10, 9, 10, 9, 900, complete=False),
    ]
    c = centers(rows)
    assert (c.bedtime_mean, c.bedtime_median) == (time(22, 30), time(23, 50))
    assert (c.wake_mean, c.wake_median) == (time(5, 50), time(6, 0))
    assert (c.night_sleep_mean_min, c.night_sleep_median_min) == (610, 600)
    assert (c.wakings_mean, c.wakings_median) == (2.3, 2.0)  # 7/3; middle of 1, 2, 4
    assert (c.longest_stretch_mean_min, c.longest_stretch_median_min) == (313, 300)
    assert (c.naps_mean, c.naps_median) == (2.3, 2.0)
    assert (c.nap_total_mean_min, c.nap_total_median_min) == (110, 120)


def test_centers_mean_bedtime_wraps_around_midnight() -> None:
    """23:50 and 00:10 average to midnight, not noon."""
    rows = [
        _row(1, "23:50", "06:00", 600, 1, 300, 2, 120),
        _row(2, "00:10", "06:00", 600, 1, 300, 2, 120),
    ]
    c = centers(rows)
    assert c.bedtime_mean == time(0, 0) and c.bedtime_median == time(0, 0)


def test_centers_agree_with_summarize_and_empty_is_none() -> None:
    sleeps = generate(date(2026, 10, 1), 40, 7.0, TZ, Profile.EARLY_WAKING, seed=3)
    rows = compute_daily(
        [Interval(s.start, s.end) for s in sleeps], TZ, date(2026, 10, 1), date(2026, 11, 9)
    )
    s = summarize(rows, date(2026, 11, 9), 7)
    c = centers([r for r in rows if s.start <= r.date <= s.end])
    assert (c.bedtime_median, c.wake_median) == (s.bedtime_median, s.wake_median)
    assert c.night_sleep_mean_min == s.night_sleep_mean_min
    assert c.wakings_mean == s.wakings_mean and c.naps_mean == s.naps_mean
    assert c.longest_stretch_median_min == s.longest_stretch_median_min
    assert c.nap_total_mean_min == s.nap_total_mean_min
    empty = centers([])
    assert empty.bedtime_mean is None and empty.wakings_median is None
