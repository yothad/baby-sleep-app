"""Sleep sessions -> one ``DailyStats`` per sleep day. Pure functions, no database.

A *sleep day* D = the naps of D (sleeps between 07:00 and 19:00, plus an early-morning
nap from 04:00) + the night that starts on the evening of D (the fixed window
19:00 D - 07:00 D+1, issue #10).
All arithmetic is done in UTC (safe across daylight-saving changes); local time is used
only to read clock times and dates. See docs/SLEEP_METRICS.md for every rule.
"""

import itertools
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from pydantic import Field

from baby_sleep.planning.contracts import Contract
from baby_sleep.sleepstats.rules import RULES, DayNightRules


@dataclass(frozen=True)
class Interval:
    """One finished sleep, in UTC."""

    start: datetime
    end: datetime

    @property
    def minutes(self) -> int:
        return _minutes(self.start, self.end)


def _minutes(a: datetime, b: datetime) -> int:
    return round((b - a).total_seconds() / 60)


class DailyStats(Contract):
    date: date
    # True when both the previous night (morning wake) and this night exist, so the
    # day's naps and wake windows are fully known. Window averages use complete days only.
    complete: bool = False

    # ---- night: starts on the evening of `date` ----
    bedtime: time | None = None  # local clock time
    # Local clock time: usually on the next calendar day, but the same evening if the
    # night ended early (rule 7, e.g. asleep 19:00-23:00).
    wake_time: time | None = None
    bedtime_at: datetime | None = None  # UTC
    wake_at: datetime | None = None  # UTC
    night_sleep_min: int | None = None
    night_awake_min: int | None = None  # total time awake between bedtime and wake
    night_wakings: int | None = None
    longest_stretch_min: int | None = None
    # Rule 7 (#10): the night ended early (e.g. asleep 19:00-23:00, then awake). Set by
    # ``night_ended_early`` when the row is computed and stored as a column, so every
    # reader (dashboard, chatbot) gets the same flag. Still counted in the averages.
    unusual: bool = False

    # ---- day: naps of `date` ----
    morning_wake: time | None = None  # end of the previous night (local)
    naps_count: int = 0
    nap_min_total: int = 0
    nap_lengths_min: list[int] = Field(default_factory=list)
    first_nap_start: time | None = None
    last_nap_end: time | None = None
    # morning wake -> nap 1 -> ... -> last nap -> bedtime. Only windows whose both ends
    # are known are included, so the first one is missing when the previous night is.
    wake_windows_min: list[int] = Field(default_factory=list)
    first_wake_window_min: int | None = None  # morning wake -> first nap (or bedtime)
    last_wake_window_min: int | None = None  # last nap (or morning wake) -> bedtime

    total_sleep_min: int | None = None  # naps + night, only when complete


def night_ended_early(
    d: date, wake_at: datetime, tz: ZoneInfo, rules: DayNightRules = RULES
) -> bool:
    """Rule 7 (#10): did the night of sleep day ``d`` end early?

    ``wake_at`` is the end of the night's last sleep (UTC). True when it is before
    ``unusual_if_night_ends_before`` (04:00) on the next calendar day: in the evening or
    the small hours. Waking for the day between 04:00 and 07:00 is early waking, and a
    night that runs on past 07:00 (rule 4) is not early at all. The flag sits on the
    night's own sleep day ``d``.
    """
    cutoff = datetime.combine(d + timedelta(days=1), rules.unusual_if_night_ends_before, tzinfo=tz)
    return wake_at < cutoff.astimezone(UTC)


def sleep_day_of(local: datetime, rules: DayNightRules = RULES) -> date:
    """The sleep day a moment belongs to: before ``night_end`` (07:00) = the previous day."""
    if local.time() >= rules.night_end:
        return local.date()
    return local.date() - timedelta(days=1)


def night_window(d: date, tz: ZoneInfo, rules: DayNightRules = RULES) -> tuple[datetime, datetime]:
    """The night window of sleep day ``d`` in UTC: [19:00 on d, 07:00 on d+1).

    Built from local clock times, so on a daylight-saving night the window is 11 or 13
    real hours long (rule 8).
    """
    start = datetime.combine(d, rules.night_start, tzinfo=tz)
    end = datetime.combine(d + timedelta(days=1), rules.night_end, tzinfo=tz)
    return start.astimezone(UTC), end.astimezone(UTC)


def is_early_morning_nap(
    start: datetime,
    prev_night_end: datetime | None,
    tz: ZoneInfo,
    rules: DayNightRules = RULES,
) -> bool:
    """Early-morning nap rule 4a (Yotam, 6 Dec; SLEEP_METRICS §2): a sleep starting
    between 04:00 and 07:00 is a nap if the baby had been awake for at least 60 minutes,
    counted from the later of ``prev_night_end`` (the end of the night's last night sleep
    so far, UTC) and 04:00 that morning. Time awake before 04:00 doesn't count (option b):
    up at 03:00 and asleep at 04:05 is one night with a waking, not a 3-hour nap.

    False when the night has no earlier sleep (then the sleep starts the night, rule 4).
    Real minutes, so a clock change inside the awake time is counted correctly (rule 8).
    """
    if prev_night_end is None:
        return False
    local = start.astimezone(tz)
    if not (rules.early_nap_from <= local.time() < rules.night_end):
        return False
    four = datetime.combine(local.date(), rules.early_nap_from, tzinfo=tz).astimezone(UTC)
    return _minutes(max(prev_night_end, four), start) >= rules.early_nap_min_awake_min


def is_night_sleep(
    s: Interval,
    next_night_start: datetime | None,
    tz: ZoneInfo,
    rules: DayNightRules = RULES,
    prev_night_end: datetime | None = None,
) -> bool:
    """Does this sleep count as night? Rules 1, 3, 4 and 5 of issue #10, and the
    early-morning nap rule.

    ``next_night_start`` is the start of the following sleep if that sleep counts as
    night, else None. ``prev_night_end`` is the end of the same night's last night sleep
    before this one, else None. ``_night_sleeps`` works both out.
    """
    local_start = s.start.astimezone(tz)
    w_start, w_end = night_window(sleep_day_of(local_start, rules), tz, rules)
    # Rules 1 and 4: a sleep that starts inside the window is night. One that starts
    # before 07:00 is inside the previous evening's window by construction, unless the
    # baby was up for an hour or more first (early-morning nap).
    if w_start <= s.start < w_end:
        return not is_early_morning_nap(s.start, prev_night_end, tz, rules)
    # Started on day D between 07:00 and 19:00.
    if local_start.time() < rules.nap_if_starts_before:
        return False  # rule 5: a nap, even a long one past 19:00; the next sleep starts the night
    # Rule 3, a sleep starting 17:00-19:00: night if it lasts past 19:30, or if the night's
    # next sleep starts within 30 min of it ending. That covers a catnap that ends before
    # 19:00 too (18:00-18:50, bed by 19:20: Yotam, 6 Dec). Otherwise the day's last nap.
    late_end = datetime.combine(local_start.date(), rules.catnap_night_if_ends_after, tzinfo=tz)
    if s.end > late_end.astimezone(UTC):
        return True
    return (
        next_night_start is not None
        and _minutes(s.end, next_night_start) <= rules.catnap_link_gap_min
    )


def _night_sleeps(
    intervals: list[Interval], tz: ZoneInfo, rules: DayNightRules = RULES
) -> set[Interval]:
    """The sleeps that count as night (``is_night_sleep``), deciding rule 3's link and
    the early-morning nap rule (rule 4a)."""
    items = sorted(intervals, key=lambda iv: iv.start)
    # Forwards: the end of the night so far before each sleep (early-morning nap rule).
    # Checked without the next sleep: that finds every sleep that is night on its own
    # (in the window, or a 17:00-19:00 sleep running past 19:30). A catnap that is night
    # only through rule 3's link is always followed by a night sleep that ends later.
    prev_night_end: dict[Interval, datetime | None] = {}
    night_so_far: dict[date, datetime] = {}
    for s in items:
        day = sleep_day_of(s.start.astimezone(tz), rules)
        prev = night_so_far.get(day)
        prev_night_end[s] = prev
        if is_night_sleep(s, None, tz, rules, prev):
            night_so_far[day] = s.end if prev is None else max(prev, s.end)

    night: set[Interval] = set()
    # Backwards, so each sleep knows whether the one after it is night (rule 3's link).
    next_night_start: datetime | None = None
    for s in reversed(items):
        if is_night_sleep(s, next_night_start, tz, rules, prev_night_end[s]):
            night.add(s)
            next_night_start = s.start
        else:
            next_night_start = None
    return night


@dataclass(frozen=True)
class SleepLabel:
    """Where one sleep belongs: its sleep day (local date) and whether it is night sleep."""

    sleep_day: date
    night: bool


def label_sleeps(
    intervals: list[Interval], tz: ZoneInfo, rules: DayNightRules = RULES
) -> dict[Interval, SleepLabel]:
    """Label each sleep with its sleep day and night/nap. **The one place that decides
    which day a sleep belongs to** (SLEEP_METRICS §1, #14).

    ``compute_daily`` (so the dashboard and the chatbot), ``find_nights``, the log, the
    Excel export and the demo all group sleeps by these labels, so they can't disagree.
    Change the day rule here only.

    Night/nap can depend on the sleeps that follow (rule 3, and catnaps can chain:
    17:00-17:30, 17:50-18:30, bed at 19:00), so pass every sleep up to the end of the last
    sleep's night window. It also depends on the sleeps before (rule 4a: a 04:00-07:00
    sleep is a nap after 60+ min awake since the night's last sleep, counted from 04:00 at
    the earliest), so also pass every
    sleep that ends after 19:00 of the first sleep's sleep day. An ongoing sleep can be
    passed with ``end`` = now (rule 9).
    """
    in_night = _night_sleeps(intervals, tz, rules)
    return {s: SleepLabel(_day_of(s, s in in_night, tz, rules), s in in_night) for s in intervals}


def _day_of(s: Interval, night: bool, tz: ZoneInfo, rules: DayNightRules) -> date:
    """The day rule: a night sleep belongs to the evening its night started on
    (``sleep_day_of``); a nap to the calendar day it starts on. Naps start 04:00-19:00, so
    an early-morning nap at 06:20 (rule 4a) is that day's first nap, not part of the
    previous sleep day."""
    local_start = s.start.astimezone(tz)
    return sleep_day_of(local_start, rules) if night else local_start.date()


def _group(labels: dict[Interval, SleepLabel], night: bool) -> dict[date, list[Interval]]:
    """{sleep day: its night sleeps (or its naps), in time order}."""
    out: dict[date, list[Interval]] = {}
    for s in sorted(labels, key=lambda iv: iv.start):
        if labels[s].night == night:
            out.setdefault(labels[s].sleep_day, []).append(s)
    return out


def find_nights(
    intervals: list[Interval], tz: ZoneInfo, rules: DayNightRules = RULES
) -> dict[date, list[Interval]]:
    """Group sleeps into nights. Returns {sleep day: the night's sleeps in order}.

    Every night sleep (``is_night_sleep``) joins the night of its sleep day, however long
    the baby was awake in between (rule 2: no gap ends a night early). A sleep day with no
    night sleep has no night (rule 6).
    """
    return _group(label_sleeps(intervals, tz, rules), night=True)


def compute_daily(
    intervals: list[Interval],
    tz: ZoneInfo,
    first: date,
    last: date,
    rules: DayNightRules = RULES,
) -> list[DailyStats]:
    """DailyStats for every sleep day in [first, last] that has any sleep data.

    ``intervals`` must cover from the evening before ``first`` to the morning after
    ``last`` (finished sleeps only; an ongoing sleep is left out). Days come from
    ``label_sleeps``, the same labels the log shows.
    """
    labels = label_sleeps(intervals, tz, rules)
    nights = _group(labels, night=True)
    naps_by_day = _group(labels, night=False)

    out: list[DailyStats] = []
    d = first
    while d <= last:
        row = _day(d, nights.get(d), nights.get(d - timedelta(days=1)), naps_by_day.get(d, []), tz)
        if row is not None:
            out.append(row)
        d += timedelta(days=1)
    return out


def _day(
    d: date,
    night: list[Interval] | None,
    prev_night: list[Interval] | None,
    naps: list[Interval],
    tz: ZoneInfo,
) -> DailyStats | None:
    if night is None and prev_night is None and not naps:
        return None
    row = DailyStats(date=d)

    if night:
        gaps = [_minutes(a.end, b.start) for a, b in itertools.pairwise(night)]
        row.bedtime_at, row.wake_at = night[0].start, night[-1].end
        row.bedtime = night[0].start.astimezone(tz).time().replace(second=0, microsecond=0)
        row.wake_time = night[-1].end.astimezone(tz).time().replace(second=0, microsecond=0)
        row.night_sleep_min = sum(s.minutes for s in night)
        row.night_awake_min = sum(gaps)
        row.night_wakings = len(gaps)
        row.longest_stretch_min = max(s.minutes for s in night)
        row.unusual = night_ended_early(d, night[-1].end, tz)

    morning: datetime | None = prev_night[-1].end if prev_night else None
    if morning is not None:
        row.morning_wake = morning.astimezone(tz).time().replace(second=0, microsecond=0)

    if naps:
        row.naps_count = len(naps)
        row.nap_lengths_min = [n.minutes for n in naps]
        row.nap_min_total = sum(row.nap_lengths_min)
        row.first_nap_start = naps[0].start.astimezone(tz).time().replace(second=0, microsecond=0)
        row.last_nap_end = naps[-1].end.astimezone(tz).time().replace(second=0, microsecond=0)

    # Wake windows: awake stretches between consecutive known points of the day.
    points: list[tuple[datetime, datetime]] = []  # (awake from, awake until)
    awake_from = morning
    for n in naps:
        if awake_from is not None:
            points.append((awake_from, n.start))
        awake_from = n.end
    if night and awake_from is not None:
        points.append((awake_from, night[0].start))
    row.wake_windows_min = [_minutes(a, b) for a, b in points]
    if row.wake_windows_min:
        if morning is not None:
            row.first_wake_window_min = row.wake_windows_min[0]
        if night:
            row.last_wake_window_min = row.wake_windows_min[-1]

    row.complete = bool(night) and prev_night is not None
    if row.complete and row.night_sleep_min is not None:
        row.total_sleep_min = row.night_sleep_min + row.nap_min_total
    return row


def night_settled(
    row: DailyStats,
    now: datetime,
    open_since: datetime | None,
    tz: ZoneInfo,
    rules: DayNightRules = RULES,
) -> bool:
    """Is this night over? Decided at read time, because it depends on 'now'.

    The night is over once its window has closed (07:00, since a sleep starting before
    then may still join it, rule 4) and its last sleep has ended. An open sleep that
    started after the night's last wake but before 07:00 belongs to this night, so the
    night is still in progress and stays out of the averages until that sleep ends
    (rule 9), unless it is an early-morning nap (awake 60+ min first, counted from 04:00).
    """
    if row.wake_at is None:
        return False
    _, w_end = night_window(row.date, tz, rules)
    if (
        open_since is not None
        and row.wake_at <= open_since < w_end
        and not is_early_morning_nap(open_since, row.wake_at, tz, rules)
    ):
        return False
    return now >= max(w_end, row.wake_at)
