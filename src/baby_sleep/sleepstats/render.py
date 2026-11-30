"""Compact text tables of the window summaries, for the LLM prompt (and the numbers check).

Two small tables (night, day) cover all six windows in about 250 tokens. Durations are
written ``8h05`` / ``45m`` and clock times ``20:45`` so the numbers check can parse them.
"""

from datetime import time

from baby_sleep.sleepstats.daily import DailyStats
from baby_sleep.sleepstats.windows import WindowSummary

DASH = "-"


def dur(minutes: float | None) -> str:
    if minutes is None:
        return DASH
    m = round(minutes)
    return f"{m // 60}h{m % 60:02d}" if m >= 60 else f"{m}m"


def clock(t: time | None) -> str:
    return t.strftime("%H:%M") if t else DASH


def num(x: float | int | None) -> str:
    if x is None:
        return DASH
    return f"{x:g}" if isinstance(x, float) else str(x)


def _row(cells: list[str], widths: list[int]) -> str:
    return "  ".join(c.ljust(w) for c, w in zip(cells, widths, strict=True)).rstrip()


NIGHT_COLS = ["", "bed", "wake", "sleep", "awake", "wakings", "longest"]
DAY_COLS = ["", "naps", "nap_total", "nap_len", "first_nap", "last_nap_end", "ww_first", "ww_last"]


def _night_day(d: DailyStats) -> list[str]:
    return [
        d.date.strftime("%a %d %b"),
        clock(d.bedtime),
        clock(d.wake_time),
        dur(d.night_sleep_min),
        dur(d.night_awake_min),
        num(d.night_wakings),
        dur(d.longest_stretch_min),
    ]


def _day_day(d: DailyStats) -> list[str]:
    nap_len = dur(round(d.nap_min_total / d.naps_count)) if d.naps_count else DASH
    return [
        d.date.strftime("%a %d %b"),
        num(d.naps_count),
        dur(d.nap_min_total) if d.naps_count else DASH,
        nap_len,
        clock(d.first_nap_start),
        clock(d.last_nap_end),
        dur(d.first_wake_window_min),
        dur(d.last_wake_window_min),
    ]


def _label(w: WindowSummary) -> str:
    return f"{w.days}d avg"


def _night_win(w: WindowSummary) -> list[str]:
    return [
        _label(w),
        clock(w.bedtime_median),
        clock(w.wake_median),
        dur(w.night_sleep_mean_min),
        dur(w.night_awake_mean_min),
        num(w.wakings_mean),
        dur(w.longest_stretch_median_min),
    ]


def _day_win(w: WindowSummary) -> list[str]:
    return [
        _label(w),
        num(w.naps_mean),
        dur(w.nap_total_mean_min),
        dur(w.nap_length_median_min),
        clock(w.first_nap_median),
        clock(w.last_nap_end_median),
        dur(w.first_wake_window_median_min),
        dur(w.last_wake_window_median_min),
    ]


def _table(header: list[str], rows: list[list[str]]) -> str:
    widths = [max(len(r[i]) for r in [header, *rows]) for i in range(len(header))]
    return "\n".join(_row(r, widths) for r in [header, *rows])


def render_windows(summaries: list[WindowSummary]) -> str:
    """Night and day tables. Per-day rows (newest first) cover the 1/2/3-day windows;
    one 'Nd avg' row per longer window (times = median, durations = mean)."""
    if not summaries:
        return "No completed nights logged yet."
    per_day = max((w for w in summaries if w.per_day), key=lambda w: w.days, default=None)
    longer = [w for w in summaries if not w.per_day]
    days = per_day.per_day if per_day else []
    night_rows = [_night_day(d) for d in days] + [_night_win(w) for w in longer]
    day_rows = [_day_day(d) for d in days] + [_day_win(w) for w in longer]
    coverage = ", ".join(f"{w.days}d: {w.complete_days}/{w.days} complete days" for w in longer)
    end = summaries[0].end.strftime("%a %d %b")
    return (
        f"Last completed night: the night of {end}. A sleep day = that day's naps + the night "
        "that starts that evening.\n"
        f"Rows by date = the last 1/2/3 days. 'Nd avg' rows: times are medians, durations "
        f"means, over complete days only ({coverage}).\n\n"
        f"NIGHT\n{_table(NIGHT_COLS, night_rows)}\n\nDAY\n{_table(DAY_COLS, day_rows)}"
    )
