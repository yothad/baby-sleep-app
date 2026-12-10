"""Daily rows -> summaries for the last 1, 2, 3, 7, 14 and 30 days.

* Every window ends with the last *completed* night (see ``night_settled``).
* Averages use complete days only, so a half-logged day can't drag the numbers.
* Clock times (bedtime, wake time) use the median; durations use the mean, computed from
  sums and counts so it's exact for any window. Nap length uses the median of all naps.
* ``centers()`` gives the mean *and* the median of the main-screen card's numbers (#32),
  so the screen can switch between them.
"""

import statistics
from collections.abc import Callable
from datetime import date, time, timedelta

from baby_sleep.planning.contracts import Contract
from baby_sleep.sleepstats.daily import DailyStats
from baby_sleep.sleepstats.rules import PER_DAY_MAX_WINDOW, WINDOWS

# Medians and means of clock times are taken on a circle cut at a quiet hour, so 23:50 and 00:10
# average to midnight instead of noon.
BEDTIME_CUT = time(12, 0)  # bedtimes: minutes after noon
MORNING_CUT = time(0, 0)  # wake times / nap times: minutes after midnight


class WindowSummary(Contract):
    days: int
    start: date
    end: date
    days_with_data: int
    complete_days: int
    per_day: list[DailyStats]  # filled for windows of <= PER_DAY_MAX_WINDOW days

    # ---- night (complete days) ----
    bedtime_median: time | None = None
    bedtime_iqr_min: int | None = None  # spread: middle 50% of bedtimes, in minutes
    wake_median: time | None = None
    night_sleep_mean_min: int | None = None
    night_awake_mean_min: int | None = None
    wakings_mean: float | None = None
    longest_stretch_median_min: int | None = None

    # ---- day (complete days) ----
    naps_mean: float | None = None
    nap_total_mean_min: int | None = None
    nap_length_median_min: int | None = None
    first_nap_median: time | None = None
    last_nap_end_median: time | None = None
    first_wake_window_median_min: int | None = None
    last_wake_window_median_min: int | None = None
    total_sleep_mean_min: int | None = None


def _to_min(t: time, cut: time) -> int:
    return (t.hour * 60 + t.minute - (cut.hour * 60 + cut.minute)) % 1440


def _from_min(m: float, cut: time) -> time:
    total = (round(m) + cut.hour * 60 + cut.minute) % 1440
    return time(total // 60, total % 60)


def clock_diff_min(a: time, b: time, cut: time) -> int:
    """``a`` minus ``b`` in minutes, on the circle cut at ``cut`` (positive = ``a`` later).

    With bedtimes cut at noon, 00:10 is 20 minutes after 23:50, not 23 h 40 min before.
    """
    return _to_min(a, cut) - _to_min(b, cut)


def median_time(times: list[time], cut: time) -> time | None:
    if not times:
        return None
    return _from_min(statistics.median(_to_min(t, cut) for t in times), cut)


def iqr_minutes(times: list[time], cut: time) -> int | None:
    if len(times) < 4:
        return None
    q1, _, q3 = statistics.quantiles([_to_min(t, cut) for t in times], n=4, method="inclusive")
    return round(q3 - q1)


def _mean(values: list[int]) -> int | None:
    return round(sum(values) / len(values)) if values else None


def _median(values: list[int]) -> int | None:
    return round(statistics.median(values)) if values else None


def _per_day(values: list[int], n: int) -> float | None:
    """Mean per complete day with one decimal (wakings, naps): the sum over ``n`` days."""
    return round(sum(values) / n, 1) if n else None


def mean_time(times: list[time], cut: time) -> time | None:
    """Mean clock time on the circle cut at ``cut`` (23:50 and 00:10 give 00:00)."""
    if not times:
        return None
    return _from_min(statistics.mean(_to_min(t, cut) for t in times), cut)


def summarize(rows: list[DailyStats], end: date, days: int) -> WindowSummary:
    start = end - timedelta(days=days - 1)
    in_win = sorted((r for r in rows if start <= r.date <= end), key=lambda r: r.date)
    done = [r for r in in_win if r.complete]

    def vals(attr: str) -> list[int]:
        return [v for r in done if (v := getattr(r, attr)) is not None]

    def times(attr: str) -> list[time]:
        return [v for r in done if (v := getattr(r, attr)) is not None]

    n = len(done)
    return WindowSummary(
        days=days,
        start=start,
        end=end,
        days_with_data=len(in_win),
        complete_days=n,
        per_day=list(reversed(in_win)) if days <= PER_DAY_MAX_WINDOW else [],
        bedtime_median=median_time(times("bedtime"), BEDTIME_CUT),
        bedtime_iqr_min=iqr_minutes(times("bedtime"), BEDTIME_CUT),
        wake_median=median_time(times("wake_time"), MORNING_CUT),
        night_sleep_mean_min=_mean(vals("night_sleep_min")),
        night_awake_mean_min=_mean(vals("night_awake_min")),
        wakings_mean=_per_day(vals("night_wakings"), n),
        longest_stretch_median_min=_median(vals("longest_stretch_min")),
        naps_mean=_per_day([r.naps_count for r in done], n),
        nap_total_mean_min=_mean([r.nap_min_total for r in done]),
        nap_length_median_min=_median([x for r in done for x in r.nap_lengths_min]),
        first_nap_median=median_time(times("first_nap_start"), MORNING_CUT),
        last_nap_end_median=median_time(times("last_nap_end"), MORNING_CUT),
        first_wake_window_median_min=_median(vals("first_wake_window_min")),
        last_wake_window_median_min=_median(vals("last_wake_window_min")),
        total_sleep_mean_min=_mean(vals("total_sleep_min")),
    )


class WindowCenters(Contract):
    """Mean and median of the main-screen card's numbers over complete days (#32), and
    of total sleep for the trends screen (#33).

    Clock times are local, on the circles of SLEEP_METRICS §7; durations are whole
    minutes; wakings and naps per day have one decimal. None when there are no complete
    days. The values ``summarize()`` also has (e.g. ``bedtime_median``) are the same.
    """

    bedtime_mean: time | None = None
    bedtime_median: time | None = None
    wake_mean: time | None = None
    wake_median: time | None = None
    night_sleep_mean_min: int | None = None
    night_sleep_median_min: int | None = None
    wakings_mean: float | None = None
    wakings_median: float | None = None
    longest_stretch_mean_min: int | None = None
    longest_stretch_median_min: int | None = None
    naps_mean: float | None = None
    naps_median: float | None = None
    nap_total_mean_min: int | None = None
    nap_total_median_min: int | None = None
    # Night + naps (``total_sleep_min``), for the trends screen's sleep-per-day chart
    # (#33). The mean is the summary's ``total_sleep_mean_min``.
    total_sleep_mean_min: int | None = None
    total_sleep_median_min: int | None = None


def centers(rows: list[DailyStats]) -> WindowCenters:
    """Mean and median of the card's numbers over the complete days in ``rows``.

    ``rows`` are one window's daily rows (e.g. ``load_daily`` for a summary's start..end);
    incomplete days are skipped, as in ``summarize()``.
    """
    done = [r for r in rows if r.complete]

    def vals(attr: str) -> list[int]:
        return [v for r in done if (v := getattr(r, attr)) is not None]

    def times(attr: str) -> list[time]:
        return [v for r in done if (v := getattr(r, attr)) is not None]

    def median1(values: list[int]) -> float | None:
        return round(statistics.median(values), 1) if values else None

    n = len(done)
    naps = [r.naps_count for r in done]
    nap_total = [r.nap_min_total for r in done]
    return WindowCenters(
        bedtime_mean=mean_time(times("bedtime"), BEDTIME_CUT),
        bedtime_median=median_time(times("bedtime"), BEDTIME_CUT),
        wake_mean=mean_time(times("wake_time"), MORNING_CUT),
        wake_median=median_time(times("wake_time"), MORNING_CUT),
        night_sleep_mean_min=_mean(vals("night_sleep_min")),
        night_sleep_median_min=_median(vals("night_sleep_min")),
        wakings_mean=_per_day(vals("night_wakings"), n),
        wakings_median=median1(vals("night_wakings")),
        longest_stretch_mean_min=_mean(vals("longest_stretch_min")),
        longest_stretch_median_min=_median(vals("longest_stretch_min")),
        naps_mean=_per_day(naps, n),
        naps_median=median1(naps),
        nap_total_mean_min=_mean(nap_total),
        nap_total_median_min=_median(nap_total),
        total_sleep_mean_min=_mean(vals("total_sleep_min")),
        total_sleep_median_min=_median(vals("total_sleep_min")),
    )


def summarize_all(
    rows: list[DailyStats], end: date, windows: tuple[int, ...] = WINDOWS
) -> list[WindowSummary]:
    return [summarize(rows, end, d) for d in windows]


def last_completed_night(
    rows: list[DailyStats], settled: Callable[[DailyStats], bool]
) -> date | None:
    """Latest sleep day whose night is over."""
    for r in sorted(rows, key=lambda r: r.date, reverse=True):
        if r.wake_at is not None and settled(r):
            return r.date
    return None
