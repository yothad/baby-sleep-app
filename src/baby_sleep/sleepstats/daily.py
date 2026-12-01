"""Sleep sessions -> one ``DailyStats`` per sleep day. Pure functions, no database.

A *sleep day* D = the naps of D + the night that starts on the evening of D.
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
    wake_time: time | None = None  # local clock time (on the next calendar day)
    bedtime_at: datetime | None = None  # UTC
    wake_at: datetime | None = None  # UTC
    night_sleep_min: int | None = None
    night_awake_min: int | None = None  # total time awake between bedtime and wake
    night_wakings: int | None = None
    longest_stretch_min: int | None = None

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


def sleep_day_of(local: datetime, rules: DayNightRules = RULES) -> date:
    """The sleep day a moment belongs to: before ``day_boundary`` = the previous day."""
    if local.time() >= rules.day_boundary:
        return local.date()
    return local.date() - timedelta(days=1)


def _is_evening(local: datetime, rules: DayNightRules) -> bool:
    t = local.time()
    return t >= rules.night_earliest_start or t < rules.day_boundary


def find_nights(
    intervals: list[Interval], tz: ZoneInfo, rules: DayNightRules = RULES
) -> dict[date, list[Interval]]:
    """Group sleeps into nights. Returns {sleep day: the night's segments in order}.

    1. A night starts with the first evening sleep (>= night_earliest_start) of a sleep
       day that lasts >= min_first_night_sleep_min, or is followed by another sleep
       within max_link_gap_min.
    2. Before morning (day_boundary), the next sleep joins the night if the gap is
       <= max_night_awake_gap_min.
    3. After morning, the next sleep joins only if the gap is < min_morning_awake_min.
    """
    items = sorted(intervals, key=lambda iv: iv.start)
    nights: dict[date, list[Interval]] = {}
    i = 0
    while i < len(items):
        s = items[i]
        local = s.start.astimezone(tz)
        d = sleep_day_of(local, rules)
        linked = (
            i + 1 < len(items) and _minutes(s.end, items[i + 1].start) <= rules.max_link_gap_min
        )
        starts_night = (
            d not in nights
            and _is_evening(local, rules)
            and (s.minutes >= rules.min_first_night_sleep_min or linked)
        )
        if not starts_night:
            i += 1
            continue
        morning = datetime.combine(d + timedelta(days=1), rules.day_boundary, tzinfo=tz)
        morning_utc = morning.astimezone(UTC)
        segs = [s]
        j = i + 1
        while j < len(items):
            prev, nxt = segs[-1], items[j]
            gap = _minutes(prev.end, nxt.start)
            if prev.end < morning_utc:
                joins = gap <= rules.max_night_awake_gap_min
            else:
                joins = gap < rules.min_morning_awake_min
            if not joins:
                break
            segs.append(nxt)
            j += 1
        nights[d] = segs
        i = j
    return nights


def compute_daily(
    intervals: list[Interval],
    tz: ZoneInfo,
    first: date,
    last: date,
    rules: DayNightRules = RULES,
) -> list[DailyStats]:
    """DailyStats for every sleep day in [first, last] that has any sleep data.

    ``intervals`` must cover from the evening before ``first`` to the morning after
    ``last`` (finished sleeps only; an ongoing sleep is left out).
    """
    nights = find_nights(intervals, tz, rules)
    in_night = {iv for segs in nights.values() for iv in segs}
    naps_by_day: dict[date, list[Interval]] = {}
    for iv in sorted(intervals, key=lambda x: x.start):
        if iv not in in_night:
            naps_by_day.setdefault(sleep_day_of(iv.start.astimezone(tz), rules), []).append(iv)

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

    A night is over once the baby has been awake long enough after the last wake
    (min_morning_awake_min after morning, max_night_awake_gap_min before it) without
    falling asleep again.
    """
    if row.wake_at is None:
        return False
    morning = datetime.combine(row.date + timedelta(days=1), rules.day_boundary, tzinfo=tz)
    before_morning = row.wake_at < morning.astimezone(UTC)
    need = rules.max_night_awake_gap_min if before_morning else rules.min_morning_awake_min
    if open_since is not None and open_since >= row.wake_at:
        return _minutes(row.wake_at, open_since) >= need
    return _minutes(row.wake_at, now) >= need
