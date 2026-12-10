"""Daily sleep stats: day/night separation, wakings, wake windows, windows, timezones."""

import itertools
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from baby_sleep.chateval.scenarios import LAST_NIGHT, NOW, SCENARIOS
from baby_sleep.chateval.scenarios import World as ScenarioWorld
from baby_sleep.sleepstats.daily import (
    DailyStats,
    Interval,
    compute_daily,
    find_nights,
    night_settled,
    sleep_day_of,
)
from baby_sleep.sleepstats.fake import Profile, generate
from baby_sleep.sleepstats.render import render_windows
from baby_sleep.sleepstats.rules import LAST_NIGHT_SEARCH_DAYS
from baby_sleep.sleepstats.store import window_summaries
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


# ---- Fixed night window 19:00-07:00 (issue #10, Yotam's rules 1-9) ----


def _rows(log: list[Interval], first: str, last: str) -> dict[date, DailyStats]:
    rows = compute_daily(log, TZ, date.fromisoformat(first), date.fromisoformat(last))
    return {r.date: r for r in rows}


def test_split_night_never_gives_negative_wake_window_or_night_nap() -> None:
    """The failing example from issue #10: a 3.5 h waking used to turn into a 'nap'."""
    ivs = [
        iv("2026-11-01", "19:00", "2026-11-02", "06:30"),
        iv("2026-11-02", "09:00", "2026-11-02", "10:00"),
        iv("2026-11-02", "13:00", "2026-11-02", "14:30"),
        iv("2026-11-02", "19:00", "2026-11-02", "23:00"),
        iv("2026-11-03", "02:30", "2026-11-03", "06:30"),
        iv("2026-11-03", "09:00", "2026-11-03", "10:00"),
        iv("2026-11-03", "19:00", "2026-11-04", "06:00"),
    ]
    rows = _rows(ivs, "2026-11-02", "2026-11-03")
    for r in rows.values():
        assert all(w >= 0 for w in r.wake_windows_min), r.wake_windows_min
    assert 240 not in rows[date(2026, 11, 2)].nap_lengths_min  # the 02:30 sleep is not a nap
    assert rows[date(2026, 11, 2)].wake_windows_min == [150, 180, 270]
    assert rows[date(2026, 11, 3)].morning_wake == time(6, 30)


def test_rule1_sleep_touching_the_window_counts_entirely_as_night() -> None:
    log = [
        iv("2026-11-10", "12:00", "2026-11-10", "13:00"),  # daytime: a nap
        iv("2026-11-10", "18:00", "2026-11-11", "02:00"),  # starts before 19:00
        iv("2026-11-11", "03:00", "2026-11-11", "08:30"),  # ends after 07:00
    ]
    d = _rows(log, "2026-11-10", "2026-11-10")[date(2026, 11, 10)]
    assert d.bedtime == time(18, 0) and d.wake_time == time(8, 30)
    assert d.night_sleep_min == 8 * 60 + 5 * 60 + 30  # every minute of both sleeps
    assert d.nap_lengths_min == [60]


def test_rule2_any_awake_time_between_night_sleeps_is_a_waking() -> None:
    log = [
        iv("2026-11-10", "19:00", "2026-11-10", "22:00"),
        iv("2026-11-11", "03:00", "2026-11-11", "06:30"),  # 5 h awake: still one night
    ]
    nights = find_nights(log, TZ)
    assert list(nights) == [date(2026, 11, 10)] and len(nights[date(2026, 11, 10)]) == 2
    d = _rows(log, "2026-11-10", "2026-11-10")[date(2026, 11, 10)]
    assert d.night_wakings == 1 and d.night_awake_min == 300
    assert d.wake_time == time(6, 30) and not d.unusual


def test_rule3_late_catnap_is_a_nap_unless_it_runs_late_or_links_to_the_night() -> None:
    # Ends 19:10, next sleep 50 min later: the day's last nap.
    nap = [
        iv("2026-11-10", "18:30", "2026-11-10", "19:10"),
        iv("2026-11-10", "20:00", "2026-11-11", "06:00"),
    ]
    d = _rows(nap, "2026-11-10", "2026-11-10")[date(2026, 11, 10)]
    assert d.nap_lengths_min == [40] and d.last_nap_end == time(19, 10)
    assert d.bedtime == time(20, 0) and d.last_wake_window_min == 50
    # Next sleep within 30 min: the catnap starts the night, the gap is a waking.
    linked = [nap[0], iv("2026-11-10", "19:30", "2026-11-11", "06:00")]
    d = _rows(linked, "2026-11-10", "2026-11-10")[date(2026, 11, 10)]
    assert d.naps_count == 0 and d.bedtime == time(18, 30)
    assert d.night_wakings == 1 and d.night_awake_min == 20
    # Lasts past 19:30: night on its own.
    long = [iv("2026-11-10", "18:30", "2026-11-10", "19:45")]
    d = _rows(long, "2026-11-10", "2026-11-10")[date(2026, 11, 10)]
    assert d.bedtime == time(18, 30) and d.naps_count == 0
    # Exactly 19:30 is not "past" 19:30.
    edge = [iv("2026-11-10", "18:30", "2026-11-10", "19:30")]
    assert find_nights(edge, TZ) == {}
    # Ends before 19:00, and the night's first sleep starts within 30 min (by 19:20):
    # the catnap is the start of the night, and the gap is a waking (Yotam, 6 Dec).
    before = [
        iv("2026-11-10", "18:00", "2026-11-10", "18:50"),
        iv("2026-11-10", "19:20", "2026-11-11", "06:00"),
    ]
    d = _rows(before, "2026-11-10", "2026-11-10")[date(2026, 11, 10)]
    assert d.naps_count == 0 and d.bedtime == time(18, 0)
    assert d.night_wakings == 1 and d.night_awake_min == 30
    assert d.night_sleep_min == 50 + 640
    # Same catnap, but the night starts at 20:00 (70 min later): the day's last nap.
    late_bed = [before[0], iv("2026-11-10", "20:00", "2026-11-11", "06:00")]
    d = _rows(late_bed, "2026-11-10", "2026-11-10")[date(2026, 11, 10)]
    assert d.nap_lengths_min == [50] and d.last_nap_end == time(18, 50)
    assert d.bedtime == time(20, 0) and d.last_wake_window_min == 70
    assert d.night_wakings == 0
    # 31 min is past the link: still a nap.
    gap31 = [before[0], iv("2026-11-10", "19:21", "2026-11-11", "06:00")]
    assert _rows(gap31, "2026-11-10", "2026-11-10")[date(2026, 11, 10)].naps_count == 1
    # The link needs the next sleep to be night: two catnaps 20 min apart before a 20:00
    # bedtime are both naps; before a 19:10 bedtime they chain into the night.
    two = [
        iv("2026-11-10", "17:30", "2026-11-10", "18:00"),
        iv("2026-11-10", "18:20", "2026-11-10", "18:45"),
    ]
    d = _rows([*two, late_bed[1]], "2026-11-10", "2026-11-10")[date(2026, 11, 10)]
    assert d.nap_lengths_min == [30, 25] and d.bedtime == time(20, 0)
    chained = [*two, iv("2026-11-10", "19:10", "2026-11-11", "06:00")]
    d = _rows(chained, "2026-11-10", "2026-11-10")[date(2026, 11, 10)]
    assert d.naps_count == 0 and d.bedtime == time(17, 30) and d.night_wakings == 2
    # Rule 5 still wins: a sleep starting before 17:00 is a nap, even right before bed.
    afternoon = [
        iv("2026-11-10", "16:30", "2026-11-10", "18:50"),
        iv("2026-11-10", "19:00", "2026-11-11", "06:00"),
    ]
    d = _rows(afternoon, "2026-11-10", "2026-11-10")[date(2026, 11, 10)]
    assert d.nap_lengths_min == [140] and d.bedtime == time(19, 0)


def test_rule4_early_wake_then_back_to_sleep_before_0700_is_night() -> None:
    # Awake 05:45-06:30 (45 min, under the early-nap rule's 60): still the night.
    log = [
        iv("2026-11-10", "19:00", "2026-11-11", "05:45"),
        iv("2026-11-11", "06:30", "2026-11-11", "08:00"),  # starts before 07:00
    ]
    d = _rows(log, "2026-11-10", "2026-11-11")
    n = d[date(2026, 11, 10)]
    assert n.wake_time == time(8, 0) and n.night_wakings == 1 and n.night_awake_min == 45
    assert d[date(2026, 11, 11)].morning_wake == time(8, 0)
    assert d[date(2026, 11, 11)].naps_count == 0
    # A sleep starting at 07:00 or later is the first nap of the day.
    log2 = [log[0], iv("2026-11-11", "07:00", "2026-11-11", "08:00")]
    d2 = _rows(log2, "2026-11-10", "2026-11-11")
    assert d2[date(2026, 11, 10)].wake_time == time(5, 45)
    assert d2[date(2026, 11, 11)].nap_lengths_min == [60]


def test_early_nap_rule_sleep_from_0400_after_60_min_awake_is_a_nap() -> None:
    """Yotam, 6 Dec: a sleep starting 04:00-07:00 is a nap if the baby had been awake for
    at least 60 min since the night's last sleep ended, counted from 04:00 at the earliest
    (option b). The morning wake is the night's end."""
    # Up at 04:48, asleep 06:20-06:50 (92 min awake): the day's first nap.
    log = [
        iv("2026-11-10", "19:00", "2026-11-11", "04:48"),
        iv("2026-11-11", "06:20", "2026-11-11", "06:50"),
        iv("2026-11-11", "19:00", "2026-11-12", "06:00"),
    ]
    d = _rows(log, "2026-11-10", "2026-11-11")
    assert d[date(2026, 11, 10)].wake_time == time(4, 48)
    assert d[date(2026, 11, 10)].night_wakings == 0
    assert d[date(2026, 11, 11)].morning_wake == time(4, 48)
    assert d[date(2026, 11, 11)].nap_lengths_min == [30]
    assert d[date(2026, 11, 11)].first_nap_start == time(6, 20)
    assert d[date(2026, 11, 11)].first_wake_window_min == 92
    assert not d[date(2026, 11, 10)].unusual
    # Up at 05:30, asleep again 06:10 (40 min awake): back to sleep, still the night.
    back = [
        iv("2026-11-10", "19:00", "2026-11-11", "05:30"),
        iv("2026-11-11", "06:10", "2026-11-11", "07:30"),
    ]
    n = _rows(back, "2026-11-10", "2026-11-10")[date(2026, 11, 10)]
    assert n.wake_time == time(7, 30) and n.night_wakings == 1 and n.night_awake_min == 40
    # Exactly 60 min awake is a nap.
    sixty = [
        iv("2026-11-10", "19:00", "2026-11-11", "05:00"),
        iv("2026-11-11", "06:00", "2026-11-11", "06:40"),
    ]
    d = _rows(sixty, "2026-11-10", "2026-11-11")
    assert d[date(2026, 11, 10)].wake_time == time(5, 0)
    assert d[date(2026, 11, 11)].nap_lengths_min == [40]
    # 59 min is still the night.
    fifty_nine = [sixty[0], iv("2026-11-11", "05:59", "2026-11-11", "06:40")]
    n = _rows(fifty_nine, "2026-11-10", "2026-11-10")[date(2026, 11, 10)]
    assert n.wake_time == time(6, 40) and n.night_wakings == 1
    # A long waking before 04:00 never makes a nap: 01:00-02:30 awake, asleep from 02:30.
    early_hours = [
        iv("2026-11-10", "19:00", "2026-11-11", "01:00"),
        iv("2026-11-11", "02:30", "2026-11-11", "06:00"),
    ]
    n = _rows(early_hours, "2026-11-10", "2026-11-10")[date(2026, 11, 10)]
    assert n.wake_time == time(6, 0) and n.night_awake_min == 90
    # Yotam, 6 Dec, option (b): the 60 min count only from 04:00, from the later of the
    # night's end and 04:00. (Before his answer, awake 03:30 -> asleep 04:40 was a nap.)
    # Awake since 03:30, asleep at 04:40: 40 min from 04:00 -> back to sleep, still night.
    straddle = [
        iv("2026-11-10", "19:00", "2026-11-11", "03:30"),
        iv("2026-11-11", "04:40", "2026-11-11", "06:30"),
    ]
    n = _rows(straddle, "2026-11-10", "2026-11-10")[date(2026, 11, 10)]
    assert n.wake_time == time(6, 30) and n.night_wakings == 1 and n.night_awake_min == 70
    assert not n.unusual
    # Night 19:00-03:00, asleep 04:05: 5 min from 04:00 -> one night with a 65 min waking.
    three = [
        iv("2026-11-10", "19:00", "2026-11-11", "03:00"),
        iv("2026-11-11", "04:05", "2026-11-11", "07:30"),
    ]
    n = _rows(three, "2026-11-10", "2026-11-10")[date(2026, 11, 10)]
    assert n.wake_time == time(7, 30) and n.night_awake_min == 65
    # Night ends before 04:00 (03:30): asleep at 05:00 is exactly 60 min from 04:00 -> a
    # nap (and the night, ending 03:30, is flagged unusual, rule 7); 04:59 is 59 -> night.
    from_four = [straddle[0], iv("2026-11-11", "05:00", "2026-11-11", "05:40")]
    d = _rows(from_four, "2026-11-10", "2026-11-11")
    assert d[date(2026, 11, 10)].wake_time == time(3, 30) and d[date(2026, 11, 10)].unusual
    assert d[date(2026, 11, 11)].first_nap_start == time(5, 0)
    assert d[date(2026, 11, 11)].first_wake_window_min == 90  # from the real wake, 03:30
    from_four_59 = [straddle[0], iv("2026-11-11", "04:59", "2026-11-11", "05:40")]
    n = _rows(from_four_59, "2026-11-10", "2026-11-10")[date(2026, 11, 10)]
    assert n.wake_time == time(5, 40) and n.night_wakings == 1
    # Night ends after 04:00 (05:10): the 60 min count from 05:10. 06:20 is 70 -> a nap.
    after_four = [
        iv("2026-11-10", "19:00", "2026-11-11", "05:10"),
        iv("2026-11-11", "06:20", "2026-11-11", "06:50"),
    ]
    d = _rows(after_four, "2026-11-10", "2026-11-11")
    assert d[date(2026, 11, 10)].wake_time == time(5, 10)
    assert d[date(2026, 11, 11)].nap_lengths_min == [30]
    # The 60 min count from the night's last *night* sleep: after an early nap, another
    # sleep before 07:00 is a nap too.
    two_naps = [*log[:2], iv("2026-11-11", "06:55", "2026-11-11", "07:20")]
    d = _rows(two_naps, "2026-11-10", "2026-11-11")
    assert d[date(2026, 11, 11)].nap_lengths_min == [30, 25]
    # The night's only sleep may start before 19:00 (rule 3: 18:30, runs past 19:30); the
    # 60 min still count from its end.
    evening = [
        iv("2026-11-10", "18:30", "2026-11-11", "04:48"),
        iv("2026-11-11", "06:20", "2026-11-11", "06:50"),
    ]
    d = _rows(evening, "2026-11-10", "2026-11-11")
    assert d[date(2026, 11, 10)].wake_time == time(4, 48)
    assert d[date(2026, 11, 11)].nap_lengths_min == [30]


def test_rule5_sleep_starting_before_1700_is_a_nap_even_past_1900() -> None:
    log = [
        iv("2026-11-10", "16:30", "2026-11-10", "19:20"),
        iv("2026-11-10", "21:00", "2026-11-11", "06:00"),
    ]
    d = _rows(log, "2026-11-10", "2026-11-10")[date(2026, 11, 10)]
    assert d.nap_lengths_min == [170] and d.last_nap_end == time(19, 20)
    assert d.bedtime == time(21, 0) and d.night_wakings == 0


def test_rule6_day_without_sleep_in_the_window_has_no_night_and_is_left_out() -> None:
    log = [
        iv("2026-11-09", "19:00", "2026-11-10", "06:00"),
        iv("2026-11-10", "09:00", "2026-11-10", "10:00"),  # travel day: a nap, no night
        iv("2026-11-11", "09:00", "2026-11-11", "10:00"),
        iv("2026-11-11", "19:00", "2026-11-12", "06:00"),
        iv("2026-11-12", "09:00", "2026-11-12", "10:00"),
        iv("2026-11-12", "19:00", "2026-11-13", "05:00"),
    ]
    rows = _rows(log, "2026-11-10", "2026-11-12")
    d = rows[date(2026, 11, 10)]
    assert d.bedtime is None and d.night_sleep_min is None and not d.complete
    w = summarize(list(rows.values()), date(2026, 11, 12), 7)
    assert w.days_with_data == 3 and w.complete_days == 1  # only 12 Nov is complete
    assert w.night_sleep_mean_min == 600  # 12 Nov's night alone, never averaged with a 0


def test_rule7_night_ending_early_is_flagged_unusual() -> None:
    log = [
        iv("2026-11-10", "19:00", "2026-11-10", "23:00"),  # awake till the morning
        iv("2026-11-11", "09:00", "2026-11-11", "10:00"),
    ]
    rows = _rows(log, "2026-11-10", "2026-11-11")
    n = rows[date(2026, 11, 10)]
    assert n.bedtime == time(19, 0) and n.wake_time == time(23, 0)
    assert n.night_sleep_min == 240 and n.unusual
    assert rows[date(2026, 11, 11)].morning_wake == time(23, 0)
    assert rows[date(2026, 11, 11)].wake_windows_min == [600]
    # An early riser (up at 05:00 for the day) is early waking, not an unusual night.
    early = [iv("2026-11-10", "19:00", "2026-11-11", "05:00")]
    assert not _rows(early, "2026-11-10", "2026-11-10")[date(2026, 11, 10)].unusual
    # The cut-off is 04:00 on the next day: 03:59 is unusual, 04:00 isn't.
    small_hours = [iv("2026-11-10", "19:00", "2026-11-11", "03:59")]
    assert _rows(small_hours, "2026-11-10", "2026-11-10")[date(2026, 11, 10)].unusual
    at_cutoff = [iv("2026-11-10", "19:00", "2026-11-11", "04:00")]
    assert not _rows(at_cutoff, "2026-11-10", "2026-11-10")[date(2026, 11, 10)].unusual
    # A night that runs past noon (back to sleep at 05:40, rule 4) didn't end early.
    late = [early[0], iv("2026-11-11", "05:40", "2026-11-11", "12:30")]
    n_late = _rows(late, "2026-11-10", "2026-11-10")[date(2026, 11, 10)]
    assert n_late.wake_time == time(12, 30) and not n_late.unusual


def test_rule8_window_is_clock_time_and_durations_are_real_minutes() -> None:
    # Israel leaves summer time on 2026-10-25 at 02:00 (clocks go back one hour).
    log = [
        iv("2026-10-24", "19:00", "2026-10-25", "05:00"),
        iv("2026-10-25", "05:45", "2026-10-25", "07:30"),  # 05:45 on the clock: night
    ]
    d = _rows(log, "2026-10-24", "2026-10-24")[date(2026, 10, 24)]
    assert d.wake_time == time(7, 30) and d.night_wakings == 1
    assert d.night_sleep_min == 11 * 60 + 105  # 10 clock hours, 11 real hours, + 105 min
    assert d.night_awake_min == 45


def test_rule9_open_sleep_in_the_window_keeps_the_night_in_progress() -> None:
    log = [iv("2026-11-10", "19:00", "2026-11-11", "05:00")]
    r = compute_daily(log, TZ, date(2026, 11, 10), date(2026, 11, 10))[0]
    # Before 07:00 the night may still go on (rule 4), even with the baby awake.
    assert not night_settled(r, L("2026-11-11", "06:45"), None, TZ)
    assert night_settled(r, L("2026-11-11", "07:00"), None, TZ)
    # Asleep again since 05:40 (still open, 40 min awake): the night is in progress.
    assert not night_settled(r, L("2026-11-11", "09:00"), L("2026-11-11", "05:40"), TZ)
    # Asleep since 06:50 after 110 min awake: an early nap (Yotam, 6 Dec), so the night is
    # over at 07:00 even though that sleep is still going.
    assert not night_settled(r, L("2026-11-11", "06:55"), L("2026-11-11", "06:50"), TZ)
    assert night_settled(r, L("2026-11-11", "09:00"), L("2026-11-11", "06:50"), TZ)
    # A nap that started after 07:00 doesn't hold the night open.
    assert night_settled(r, L("2026-11-11", "08:00"), L("2026-11-11", "07:30"), TZ)


def test_sleep_day_cut_is_0700() -> None:
    assert sleep_day_of(L("2026-11-11", "06:59").astimezone(TZ)) == date(2026, 11, 10)
    assert sleep_day_of(L("2026-11-11", "07:00").astimezone(TZ)) == date(2026, 11, 11)


def test_fake_early_riser_first_nap_before_0700_stays_a_nap() -> None:
    """Fake early risers stay early risers (#10): with the clamp gone, their first nap may
    start before 07:00 again, and the early-nap rule keeps it a nap, not night."""
    sleeps = generate(date(2026, 10, 1), 40, 7.0, TZ, Profile.EARLY_WAKING, seed=3)
    ivs = [Interval(s.start, s.end) for s in sleeps]
    nights = find_nights(ivs, TZ)
    night_sleeps = {s for segs in nights.values() for s in segs}
    naps = [s for s in ivs if s not in night_sleeps]
    assert any(s.start.astimezone(TZ).time() < time(7, 0) for s in naps)
    assert len(nights) == 40  # one night per generated day
    # No first nap swallowed by the night: every fake night ends before 07:00.
    assert all(segs[-1].end.astimezone(TZ).time() < time(7, 0) for segs in nights.values())


def test_add_fake_days_after_a_night_ending_before_0700_does_not_overlap(
    db_session_factory,
) -> None:
    """The sleep-day cut moved to 07:00 (#10); a 06:15 wake still starts that same day."""
    from sqlalchemy import select

    from baby_sleep.devtools import add_fake_days
    from baby_sleep.models import Baby, SleepSession, SleepSource, User

    with db_session_factory() as db:
        user = User(email="fake@example.com", display_name="Fake")
        baby = Baby(name="Synthetic", timezone=str(TZ))
        db.add_all([user, baby])
        db.flush()
        db.add(
            SleepSession(
                baby_id=baby.id,
                start_at=L("2026-11-09", "19:30"),
                end_at=L("2026-11-10", "06:15"),
                source=SleepSource.MANUAL,
            )
        )
        db.flush()
        _, first, _ = add_fake_days(db, baby, user, 3, seed=1, now=L("2026-11-14", "12:00"))
        assert first == date(2026, 11, 10)
        sleeps = sorted(db.scalars(select(SleepSession)), key=lambda s: s.start_at)
        for a, b in itertools.pairwise(sleeps):
            assert a.end_at is not None and a.end_at <= b.start_at
        # The first fake sleep is a nap on 10 Nov, after the logged 06:15 wake.
        assert sleeps[1].start_at.astimezone(TZ).date() == date(2026, 11, 10)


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


def test_centers_total_sleep_mean_and_median_hand_worked() -> None:
    """Total sleep (night + naps) for the trends screen (#33), complete days only:
    720, 660, 780 -> mean 720, median 720; with a fourth day of 700 -> mean 715
    (2860/4), median 710 (middle of 700 and 720). The incomplete day is ignored."""
    rows = [_row(d, "19:00", "06:00", 600, 1, 300, 2, 120) for d in (1, 2, 3, 4, 5)]
    for r, total in zip(rows, (720, 660, 780, 700), strict=False):
        r.total_sleep_min = total
    rows[4].complete, rows[4].total_sleep_min = False, 60
    three = centers(rows[:3])
    assert (three.total_sleep_mean_min, three.total_sleep_median_min) == (720, 720)
    c = centers(rows)
    assert (c.total_sleep_mean_min, c.total_sleep_median_min) == (715, 710)
    assert centers([rows[4]]).total_sleep_median_min is None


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


def test_unusual_is_stored_by_the_stats_update_and_recompute(db_session_factory) -> None:
    """Rule 7's flag is a column (Yotam, 6 Dec): written by the normal stats update after
    a change and by recompute-stats, and read back by ``load_daily``."""
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from baby_sleep.models import Baby, SleepDailyStats, SleepSession, SleepSource
    from baby_sleep.sleepstats.store import load_daily, recompute_all, refresh_for_change

    def stored(db: Session, baby: Baby) -> bool | None:
        return db.scalar(
            select(SleepDailyStats.unusual).where(
                SleepDailyStats.baby_id == baby.id, SleepDailyStats.date == date(2026, 11, 10)
            )
        )

    with db_session_factory() as db:
        baby = Baby(name="Synthetic", timezone=str(TZ))
        db.add(baby)
        db.flush()
        s = SleepSession(
            baby_id=baby.id,
            start_at=L("2026-11-10", "19:00"),
            end_at=L("2026-11-10", "23:00"),
            source=SleepSource.MANUAL,
        )
        db.add(s)
        db.flush()
        refresh_for_change(db, baby, (s.start_at, s.end_at))
        assert stored(db, baby) is True
        [row] = load_daily(db, baby.id, date(2026, 11, 10), date(2026, 11, 10))
        assert row.unusual and row.wake_time == time(23, 0)

        # Edited to a full night: the update clears the flag.
        old_end, s.end_at = s.end_at, L("2026-11-11", "06:00")
        db.flush()
        refresh_for_change(db, baby, (s.start_at, old_end), (s.start_at, s.end_at))
        assert stored(db, baby) is False

        # recompute-stats writes the same flag.
        s.end_at = L("2026-11-11", "02:00")
        db.flush()
        recompute_all(db, baby)
        assert stored(db, baby) is True


# ---------- windows when the last logged night is a few days old (#59) ----------


def test_window_keeps_all_its_days_when_the_last_night_is_days_old(
    scenarios: ScenarioWorld,
) -> None:
    """The same window gives the same numbers whenever you look (#59).

    Synthetic baby normal14's log ends with the night of LAST_NIGHT. Six days later
    nothing new was logged, so every window still ends with LAST_NIGHT and must contain
    all its days, as it does at NOW.
    """
    baby = scenarios.baby(SCENARIOS["normal14"])
    at_now = window_summaries(scenarios.db, baby, NOW)
    six_days_later = window_summaries(scenarios.db, baby, NOW + timedelta(days=6))

    assert [w.end for w in at_now] == [LAST_NIGHT] * len(at_now)
    assert six_days_later == at_now


def test_window_does_not_depend_on_which_windows_are_asked_for(
    scenarios: ScenarioWorld,
) -> None:
    """Asking only for the 7-day window gives the same 7-day window as asking for all (#59).

    Before the fix, ``windows=(7,)`` loaded only 10 days back from today, so the 7-day
    window lost days once the last night was more than 3 days old, and vanished after 10.
    """
    baby = scenarios.baby(SCENARIOS["normal14"])
    seven = next(w for w in window_summaries(scenarios.db, baby, NOW) if w.days == 7)
    for later in (6, 20):
        now = NOW + timedelta(days=later)
        assert window_summaries(scenarios.db, baby, now, windows=(7,)) == [seven]


def test_no_summaries_once_the_last_night_is_too_old(scenarios: ScenarioWorld) -> None:
    """The last completed night is searched for in the last LAST_NIGHT_SEARCH_DAYS days
    only (SLEEP_METRICS §7): beyond that there's nothing recent to summarise."""
    baby = scenarios.baby(SCENARIOS["normal14"])
    today = NOW.astimezone(ZoneInfo(baby.timezone)).date()
    for windows in ((7,), (1, 2, 3, 7, 14, 30)):
        just_in = NOW + timedelta(days=LAST_NIGHT_SEARCH_DAYS - (today - LAST_NIGHT).days)
        assert window_summaries(scenarios.db, baby, just_in, windows=windows) != []
        too_old = just_in + timedelta(days=1)
        assert window_summaries(scenarios.db, baby, too_old, windows=windows) == []
