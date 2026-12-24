"""This week vs last week and vs 30 days, in plain words (#34): the numbers side.

``sleepstats.compare`` decides, for each number on the comparison, its change and whether
that change is big enough to report or is "about the same" (thresholds in
``sleepstats.rules.STABLE``). The sizes must be exactly the differences between the
``summarize()`` windows, so these tests compare with ``summarize()`` itself, and test the
thresholds just below, at and just above each edge.
"""

from datetime import date, time, timedelta
from typing import cast

import pytest

from baby_sleep.sleepstats.compare import (
    KIND,
    METRICS,
    Change,
    Metric,
    WeekComparison,
    classify,
    compare_week,
    min_complete_days,
)
from baby_sleep.sleepstats.daily import DailyStats
from baby_sleep.sleepstats.rules import STABLE, StableThresholds
from baby_sleep.sleepstats.windows import summarize

END = date(2026, 11, 29)  # the last completed night (a Sunday)


def _row(
    d: date,
    *,
    bedtime: time = time(19, 30),
    wake: time = time(6, 30),
    night: int = 600,
    wakings: int = 2,
    naps: int = 120,
    complete: bool = True,
) -> DailyStats:
    """One synthetic complete sleep day with the numbers the comparison reads."""
    return DailyStats(
        date=d,
        complete=complete,
        bedtime=bedtime,
        wake_time=wake,
        night_sleep_min=night,
        night_wakings=wakings,
        naps_count=2,
        nap_min_total=naps,
        nap_lengths_min=[naps // 2, naps - naps // 2],
        total_sleep_min=night + naps if complete else None,
    )


def _days(first: date, n: int, **kw: object) -> list[DailyStats]:
    return [_row(first + timedelta(days=i), **kw) for i in range(n)]  # type: ignore[arg-type]


def _month(this_week: dict[str, object], last_week: dict[str, object]) -> list[DailyStats]:
    """30 days: the 23 older days (last week's 7 among them) like ``last_week``, the
    newest 7 like ``this_week``."""
    start = END - timedelta(days=29)
    return _days(start, 23, **last_week) + _days(END - timedelta(days=6), 7, **this_week)


def _changes(cmp: WeekComparison, against: str) -> dict[str, Change]:
    c = next(c for c in cmp.comparisons if c.against == against)
    return {ch.metric: ch for ch in c.changes}


# ---------- thresholds: just below / at / just above ----------


@pytest.mark.parametrize("metric", ["bedtime", "wake_time"])
@pytest.mark.parametrize(
    ("diff", "want"),
    [
        (14, "same"),
        (15, "up"),
        (16, "up"),
        (-14, "same"),
        (-15, "down"),
        (-16, "down"),
        (0, "same"),
    ],
)
def test_clock_threshold_is_15_min(metric, diff, want):
    assert classify(metric, diff, None) == want


@pytest.mark.parametrize(
    ("diff", "want"),
    [(0.4, "same"), (0.5, "up"), (0.6, "up"), (-0.4, "same"), (-0.5, "down"), (-0.6, "down")],
)
def test_wakings_threshold_is_half_a_night(diff, want):
    assert classify("night_wakings", diff, 2.0) == want


@pytest.mark.parametrize(
    ("diff", "baseline", "want"),
    [
        # Short baseline (120 min naps): 10% is 12 min, so the 15-minute rule decides.
        (14, 120, "same"),
        (15, 120, "up"),
        (16, 120, "up"),
        (-15, 120, "down"),
        (-14, 120, "same"),
        # Long baseline (300 min of naps): 15 min is only 5%, so the 10% rule decides.
        (29, 300, "same"),
        (30, 300, "up"),
        (31, 300, "up"),
        (-29, 300, "same"),
        (-30, 300, "down"),
        # Exactly 150 min: both edges meet at 15 min.
        (15, 150, "up"),
        (14, 150, "same"),
        # Nothing before (e.g. no naps last week): any 15+ min is a change.
        (15, 0, "up"),
        (14, 0, "same"),
    ],
)
def test_daytime_sleep_needs_15_min_and_10_percent(diff, baseline, want):
    """The baselines are nap-sized (0-300 min) so that both halves of the rule, 15 min
    and 10%, decide some of the cases (#97 moved night and total sleep to a fixed 30)."""
    assert classify("nap_min_total", diff, baseline) == want


@pytest.mark.parametrize("metric", ["night_sleep_min", "total_sleep_min"])
@pytest.mark.parametrize("baseline", [0, 120, 600, 780])
@pytest.mark.parametrize(
    ("diff", "want"),
    [
        (29, "same"),
        (30, "up"),
        (31, "up"),
        (-29, "same"),
        (-30, "down"),
        (-31, "down"),
        (0, "same"),
    ],
)
def test_night_and_total_sleep_need_a_fixed_30_min(metric, baseline, diff, want):
    """#97: 30 min whatever the earlier value; no percentage (10% of 600 would be 60)."""
    assert classify(metric, diff, baseline) == want


def test_thresholds_can_be_changed_in_one_place():
    loose = StableThresholds(
        clock_min=30, wakings_per_night=1.0, night_total_min=5, daytime_min=5, daytime_pct=0
    )
    assert classify("bedtime", 20, None, loose) == "same"
    assert classify("night_wakings", 0.9, 2.0, loose) == "same"
    assert classify("night_sleep_min", 5, 600, loose) == "up"
    assert classify("total_sleep_min", 5, 720, loose) == "up"
    assert classify("nap_min_total", 5, 600, loose) == "up"


def test_a_new_metric_must_get_its_own_threshold(monkeypatch):
    """A metric added later (say, a longest stretch) must not quietly get the 30-minute
    rule of night and total sleep (review of PR #100): classify() refuses it instead."""
    monkeypatch.setitem(KIND, "longest_stretch_min", "duration")
    with pytest.raises(ValueError, match="longest_stretch_min"):
        # cast: on purpose a metric that the `Metric` type doesn't list yet.
        classify(cast(Metric, "longest_stretch_min"), 40, 300)


def test_defaults_match_the_decisions():
    """#34 (Yotam, 5 Dec) and #97 (Yotam, 6 Dec), until the analysis (#37) gives real ones."""
    assert STABLE.night_total_min == 30
    assert (STABLE.daytime_min, STABLE.daytime_pct, STABLE.clock_min) == (15, 10, 15)
    assert STABLE.wakings_per_night == 0.5


# ---------- direction and size match summarize() ----------


def test_sizes_are_the_differences_between_the_summaries():
    rows = _month(
        {"bedtime": time(20, 0), "wake": time(6, 20), "night": 660, "wakings": 1, "naps": 90},
        {"bedtime": time(19, 35), "wake": time(6, 30), "night": 600, "wakings": 2, "naps": 120},
    )
    cmp = compare_week(rows, END)
    week = summarize(rows, END, 7)
    prev = summarize(rows, END - timedelta(days=7), 7)

    assert (cmp.start, cmp.end, cmp.complete_days) == (week.start, week.end, 7)
    ch = _changes(cmp, "previous_week")
    assert ch["bedtime"].current == week.bedtime_median == time(20, 0)
    assert ch["bedtime"].baseline == prev.bedtime_median
    assert (ch["bedtime"].diff, ch["bedtime"].direction) == (25, "up")  # 25 min later
    assert (ch["wake_time"].diff, ch["wake_time"].direction) == (-10, "same")
    assert week.night_sleep_mean_min is not None and prev.night_sleep_mean_min is not None
    assert ch["night_sleep_min"].diff == week.night_sleep_mean_min - prev.night_sleep_mean_min
    assert (ch["night_sleep_min"].diff, ch["night_sleep_min"].direction) == (60, "up")
    assert (ch["night_wakings"].diff, ch["night_wakings"].direction) == (-1.0, "down")
    assert (ch["nap_min_total"].diff, ch["nap_min_total"].direction) == (-30, "down")
    assert (ch["total_sleep_min"].diff, ch["total_sleep_min"].direction) == (30, "up")
    assert [c.metric for c in cmp.comparisons[0].changes] == [m.metric for m in METRICS]


def test_vs_30_days_uses_the_30_day_window():
    rows = _month({"bedtime": time(20, 30)}, {"bedtime": time(19, 30)})
    cmp = compare_week(rows, END)
    month = summarize(rows, END, 30)
    c = next(c for c in cmp.comparisons if c.against == "last_30_days")
    assert (c.start, c.end, c.days, c.complete_days) == (month.start, END, 30, 30)
    bed = next(ch for ch in c.changes if ch.metric == "bedtime")
    assert bed.baseline == month.bedtime_median == time(19, 30)  # 23 of 30 days at 19:30
    assert (bed.diff, bed.direction) == (60, "up")


def test_bedtimes_across_midnight_compare_on_the_circle():
    """23:50 -> 00:10 is 20 minutes later, not 23 h 40 min earlier (SLEEP_METRICS §7)."""
    rows = _month({"bedtime": time(0, 10)}, {"bedtime": time(23, 50)})
    bed = _changes(compare_week(rows, END), "previous_week")["bedtime"]
    assert (bed.diff, bed.direction) == (20, "up")


@pytest.mark.parametrize(("extra", "want"), [(29, "same"), (30, "up"), (31, "up")])
def test_night_and_total_edges_through_the_whole_comparison(extra, want):
    """Night sleep 600 -> 629 / 630 / 631 (naps unchanged, so total sleep moves the same)."""
    rows = _month({"night": 600 + extra}, {"night": 600})
    ch = _changes(compare_week(rows, END), "previous_week")
    for metric in ("night_sleep_min", "total_sleep_min"):
        assert (ch[metric].diff, ch[metric].direction) == (extra, want)  # size always given
    assert ch["nap_min_total"].direction == "same"


def test_night_change_of_35_min_is_reported():
    """The QA case behind #97: 35 min more night sleep on a 10.5 h night is reported now."""
    ch = _changes(compare_week(_month({"night": 665}, {"night": 630}), END), "previous_week")
    assert (ch["night_sleep_min"].diff, ch["night_sleep_min"].direction) == (35, "up")


def test_everything_about_the_same():
    rows = _month({}, {})
    for c in compare_week(rows, END).comparisons:
        assert c.enough_data
        assert {ch.direction for ch in c.changes} == {"same"}
        assert {ch.diff for ch in c.changes} == {0}


def test_incomplete_days_are_left_out_like_in_summarize():
    """An incomplete day with a wild bedtime must not move the comparison."""
    rows = _month({}, {})
    rows[-1] = _row(END, bedtime=time(23, 0), complete=False)
    cmp = compare_week(rows, END)
    assert cmp.complete_days == 6
    bed = _changes(cmp, "previous_week")["bedtime"]
    assert (bed.diff, bed.direction) == (0, "same")


# ---------- too little data ----------


def test_min_complete_days_is_half_the_window_rounded_up():
    assert min_complete_days(7) == 4
    assert min_complete_days(30) == 15


@pytest.mark.parametrize(("logged", "enough"), [(3, False), (4, True)])
def test_this_week_needs_4_of_7_complete_days(logged, enough):
    rows = _days(END - timedelta(days=13), 7) + _days(END - timedelta(days=logged - 1), logged)
    cmp = compare_week(rows, END)
    prev = next(c for c in cmp.comparisons if c.against == "previous_week")
    assert cmp.complete_days == logged
    assert prev.enough_data is enough
    assert (prev.changes != []) is enough  # no directions from too few days


@pytest.mark.parametrize(("logged", "enough"), [(3, False), (4, True)])
def test_last_week_needs_4_of_7_complete_days(logged, enough):
    rows = _days(END - timedelta(days=6 + logged), logged) + _days(END - timedelta(days=6), 7)
    prev = next(c for c in compare_week(rows, END).comparisons if c.against == "previous_week")
    assert prev.complete_days == logged
    assert prev.enough_data is enough


@pytest.mark.parametrize(("older", "enough"), [(7, False), (8, True)])
def test_30_days_needs_15_complete_days(older, enough):
    """This week (7) plus ``older`` days before it: 14 complete days isn't enough, 15 is."""
    rows = _days(END - timedelta(days=6 + older), older + 7)
    c = next(c for c in compare_week(rows, END).comparisons if c.against == "last_30_days")
    assert c.complete_days == older + 7
    assert c.enough_data is enough


def test_no_rows_at_all():
    cmp = compare_week([], END)
    assert cmp.complete_days == 0
    assert all(not c.enough_data and c.changes == [] for c in cmp.comparisons)


def test_a_missing_value_has_no_direction():
    """Wake time unknown on every day of last week (e.g. not logged): no direction."""
    rows = _month({}, {})
    for i, r in enumerate(rows):
        if END - timedelta(days=13) <= r.date <= END - timedelta(days=7):
            rows[i] = r.model_copy(update={"wake_time": None})
    wake = _changes(compare_week(rows, END), "previous_week")["wake_time"]
    assert (wake.baseline, wake.diff, wake.direction) == (None, None, None)
