"""This week vs the previous week, and vs the last 30 days (#34).

The screen says it in plain words ("bedtime 25 min later", "wakings about the same");
this module decides the numbers behind those words, so the dashboard only translates:

* every value is a ``summarize()`` window value (medians for clock times, means for
  durations and wakings, complete days only, SLEEP_METRICS §7), and every change is the
  difference between two of them, so the sizes always match ``sleepstats``;
* a change is reported ("up" / "down") only when it reaches the thresholds in
  ``rules.STABLE``; smaller is "same" ("about the same");
* a period with too few complete days isn't compared at all (``enough_data`` false), so
  two logged nights can't read as a trend.

"This week" is the 7 sleep days ending with the last completed night, the same window as
the 7-day summary; "the previous week" is the 7 days before it; "the last 30 days" is the
30-day summary (which includes this week, as the 30-day average on every other screen).
"""

import math
from datetime import date, time, timedelta
from typing import Literal, NamedTuple

from baby_sleep.planning.contracts import Contract
from baby_sleep.sleepstats.daily import DailyStats
from baby_sleep.sleepstats.rules import STABLE, StableThresholds
from baby_sleep.sleepstats.windows import (
    BEDTIME_CUT,
    MORNING_CUT,
    WindowSummary,
    clock_diff_min,
    summarize,
)

Metric = Literal[
    "bedtime", "wake_time", "night_sleep_min", "night_wakings", "nap_min_total", "total_sleep_min"
]
# clock: a local time, change in minutes; duration: minutes; count: per night, one decimal.
Kind = Literal["clock", "duration", "count"]
# up = later / longer / more; down = earlier / shorter / fewer; same = about the same.
Direction = Literal["up", "down", "same"]
Against = Literal["previous_week", "last_30_days"]

WEEK = 7
MONTH = 30


class MetricSpec(NamedTuple):
    """One number on the comparison and where it comes from in ``WindowSummary``."""

    metric: Metric
    kind: Kind
    attr: str  # the WindowSummary field
    # Clock times only: where the circle is cut (SLEEP_METRICS §7); unused for the others.
    cut: time = MORNING_CUT


# In the order the screen shows them.
METRICS: tuple[MetricSpec, ...] = (
    MetricSpec("bedtime", "clock", "bedtime_median", BEDTIME_CUT),
    MetricSpec("wake_time", "clock", "wake_median", MORNING_CUT),
    MetricSpec("night_sleep_min", "duration", "night_sleep_mean_min"),
    MetricSpec("night_wakings", "count", "wakings_mean"),
    MetricSpec("nap_min_total", "duration", "nap_total_mean_min"),
    MetricSpec("total_sleep_min", "duration", "total_sleep_mean_min"),
)
KIND: dict[Metric, Kind] = {m.metric: m.kind for m in METRICS}


class Change(Contract):
    """One number this week against the baseline period.

    ``current`` / ``baseline`` are the two windows' values (a local time, minutes, or per
    night); ``diff`` is current minus baseline (minutes, or per night with one decimal).
    When either side has no value (e.g. no wake time logged all week), ``diff`` and
    ``direction`` are None.
    """

    metric: Metric
    kind: Kind
    current: time | int | float | None
    baseline: time | int | float | None
    diff: int | float | None
    direction: Direction | None


class Comparison(Contract):
    """This week against one baseline period (the previous week, or the last 30 days).

    ``start``..``end``, ``days`` and ``complete_days`` describe the *baseline* period.
    ``enough_data`` is true only when this week and the baseline both have at least
    ``min_complete_days(days)`` complete days; otherwise ``changes`` is empty.
    """

    against: Against
    start: date
    end: date
    days: int
    complete_days: int
    min_complete_days: int
    enough_data: bool
    changes: list[Change]


class WeekComparison(Contract):
    """This week (``start``..``end``, the 7-day summary's window) and its comparisons."""

    start: date
    end: date
    days: int
    complete_days: int
    min_complete_days: int
    comparisons: list[Comparison]


def min_complete_days(days: int, thresholds: StableThresholds = STABLE) -> int:
    """Complete days a ``days``-long period needs before it is compared (4 of 7, 15 of 30)."""
    return math.ceil(days * thresholds.min_complete_share)


def classify(
    metric: Metric,
    diff: float,
    baseline: float | None,
    thresholds: StableThresholds = STABLE,
) -> Direction:
    """ "up", "down" or "same" for a change of ``diff`` (current minus baseline) in ``metric``.

    Reaching a threshold counts ("at least", #34). Night and total sleep need a fixed
    number of minutes (#97). Daytime sleep needs both the minutes and the percentage of
    ``baseline``; with no baseline (0 min of naps) the minutes decide. Compared in whole
    numbers where possible so 10% of 150 is exactly 15.
    """
    size = abs(diff)
    kind = KIND[metric]
    if kind == "clock":
        big = size >= thresholds.clock_min
    elif kind == "count":
        # Wakings are means with one decimal; round the difference too, so 2.3 - 1.8
        # (0.49999... in floating point) counts as the 0.5 it is.
        big = round(size, 1) >= thresholds.wakings_per_night
    elif metric == "nap_min_total":
        base = abs(baseline or 0)
        big = size >= thresholds.daytime_min and size * 100 >= thresholds.daytime_pct * base
    elif metric in ("night_sleep_min", "total_sleep_min"):
        big = size >= thresholds.night_total_min
    else:
        # Named on purpose: a metric added to METRICS later must choose its threshold
        # here, not quietly get the 30-minute rule of night and total sleep.
        raise ValueError(f"No change threshold for metric {metric!r}")
    if not big:
        return "same"
    return "up" if diff > 0 else "down"


def _change(
    spec: MetricSpec, cur: WindowSummary, base: WindowSummary, th: StableThresholds
) -> Change:
    a = getattr(cur, spec.attr)
    b = getattr(base, spec.attr)
    diff: int | float | None = None
    direction: Direction | None = None
    if a is not None and b is not None:
        if spec.kind == "clock":
            diff = clock_diff_min(a, b, spec.cut)
        elif spec.kind == "count":
            diff = round(a - b, 1)
        else:
            diff = a - b
        direction = classify(spec.metric, diff, None if spec.kind == "clock" else b, th)
    return Change(
        metric=spec.metric, kind=spec.kind, current=a, baseline=b, diff=diff, direction=direction
    )


def compare(
    against: Against,
    current: WindowSummary,
    baseline: WindowSummary,
    thresholds: StableThresholds = STABLE,
) -> Comparison:
    """Compare two ``summarize()`` windows, metric by metric (see ``METRICS``)."""
    need = min_complete_days(baseline.days, thresholds)
    enough = (
        current.complete_days >= min_complete_days(current.days, thresholds)
        and baseline.complete_days >= need
    )
    changes = [_change(m, current, baseline, thresholds) for m in METRICS] if enough else []
    return Comparison(
        against=against,
        start=baseline.start,
        end=baseline.end,
        days=baseline.days,
        complete_days=baseline.complete_days,
        min_complete_days=need,
        enough_data=enough,
        changes=changes,
    )


def compare_week(
    rows: list[DailyStats], end: date, thresholds: StableThresholds = STABLE
) -> WeekComparison:
    """This week vs the previous week and vs the last 30 days.

    ``rows`` are the daily rows of the 30 sleep days ending with ``end`` (the last
    completed night), e.g. ``load_daily(db, baby_id, end - 29 days, end)``; extra rows
    are ignored by ``summarize()``.
    """
    week = summarize(rows, end, WEEK)
    previous = summarize(rows, end - timedelta(days=WEEK), WEEK)
    month = summarize(rows, end, MONTH)
    return WeekComparison(
        start=week.start,
        end=week.end,
        days=WEEK,
        complete_days=week.complete_days,
        min_complete_days=min_complete_days(WEEK, thresholds),
        comparisons=[
            compare("previous_week", week, previous, thresholds),
            compare("last_30_days", week, month, thresholds),
        ],
    )
