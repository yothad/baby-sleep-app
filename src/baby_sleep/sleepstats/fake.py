"""Realistic fake sleep logs, for the test user, tests and the chatbot eval.

Parameters come from the baby's age band (naps per day, wake windows), plus a
``profile`` that adds a typical problem so the chatbot has something to talk about.
Fake sleeps are marked with ``FAKE_NOTE`` so they can be found and removed.
"""

import random
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from enum import StrEnum
from zoneinfo import ZoneInfo

from baby_sleep.planning.rules import band_for
from baby_sleep.sleepstats.rules import RULES

FAKE_NOTE = "[fake]"


class Profile(StrEnum):
    NORMAL = "normal"
    EARLY_WAKING = "early-waking"  # up around 05:00
    SHORT_NAPS = "short-naps"  # 30-40 minute naps
    MANY_WAKINGS = "many-wakings"  # 3-5 wakings a night
    LATE_BEDTIME = "late-bedtime"  # bedtime around 21:30


@dataclass(frozen=True)
class FakeSleep:
    start: datetime  # UTC
    end: datetime  # UTC


def _at(d: date, hh: int, mm: int, tz: ZoneInfo, jitter_min: float, rng: random.Random) -> datetime:
    base = datetime.combine(d, time(hh, mm), tzinfo=tz).astimezone(UTC)
    return base + timedelta(minutes=rng.gauss(0, jitter_min))


def generate(
    first_day: date,
    days: int,
    age_months: float,
    tz: ZoneInfo,
    profile: Profile = Profile.NORMAL,
    seed: int | None = None,
    first_morning_wake: datetime | None = None,
    bedtime_drift_min_per_day: float = 0.0,
    wakings_drift_per_day: float = 0.0,
) -> list[FakeSleep]:
    """Sleeps for sleep days first_day .. first_day+days-1 (each: naps, then the night).

    The drift arguments make a trend for evaluation: e.g. bedtime_drift_min_per_day=2
    moves bedtime ~1 hour later over 30 days; wakings_drift_per_day=-0.1 reduces night
    wakings by ~3 over 30 days.
    """
    rng = random.Random(seed)  # noqa: S311 - fake data, not security
    band = band_for(age_months)
    naps_n = max(1, round((band.naps_per_day.min + band.naps_per_day.max) / 2 + 0.01))
    out: list[FakeSleep] = []

    wake_hm = (5, 0) if profile == Profile.EARLY_WAKING else (6, 15)
    bed_hm = (21, 30) if profile == Profile.LATE_BEDTIME else (19, 45)
    wakings_mean = {Profile.MANY_WAKINGS: 4.0}.get(profile, max(0.5, 3.0 - age_months / 4))
    # Wake windows grow through the day: weights normalised to an average of 1.
    weights = [1 + 0.25 * k for k in range(naps_n + 1)]
    weights = [w * len(weights) / sum(weights) for w in weights]

    morning = first_morning_wake or _at(first_day, *wake_hm, tz, 20, rng)
    for i in range(days):
        d = first_day + timedelta(days=i)
        target_bed = _at(d, *bed_hm, tz, 10, rng) + timedelta(minutes=bedtime_drift_min_per_day * i)
        if profile == Profile.SHORT_NAPS:
            lengths = [rng.uniform(28, 42) for _ in range(naps_n)]
        else:
            lengths = [max(25.0, rng.gauss(120 / naps_n + 30, 15)) for _ in range(naps_n)]
        day_min = (target_bed - morning).total_seconds() / 60
        ww = max(45.0, (day_min - sum(lengths)) / (naps_n + 1))
        awake_from = morning
        # ---- naps ----
        for k in range(naps_n):
            start = awake_from + timedelta(minutes=max(30, rng.gauss(ww * weights[k], 10)))
            if k == 0:
                # A sleep starting before 07:00 counts as night (SLEEP_METRICS §2, rule 4),
                # so a fake first nap never starts before then; otherwise an early riser's
                # 06:40 nap would turn into "back to sleep" and hide the early waking.
                start = max(start, datetime.combine(d, RULES.night_end, tzinfo=tz).astimezone(UTC))
            end = start + timedelta(minutes=lengths[k])
            out.append(FakeSleep(start, end))
            awake_from = end
        # ---- night ----
        # Bedtime is anchored to the day's target (so trends and "stable" are real), but
        # never sooner than 45 minutes after the last nap.
        bedtime = max(
            awake_from + timedelta(minutes=45), target_bed + timedelta(minutes=rng.gauss(0, 6))
        )
        wake = _at(d + timedelta(days=1), *wake_hm, tz, 25, rng)
        mean_today = max(0.0, wakings_mean + wakings_drift_per_day * i)
        n_wakings = max(0, round(rng.gauss(mean_today, 0.8)))
        span = (wake - bedtime).total_seconds() / 60
        cuts = sorted(rng.uniform(60, span - 40) for _ in range(n_wakings)) if span > 120 else []
        seg_start = bedtime
        for c in cuts:
            wake_at = bedtime + timedelta(minutes=c)
            if wake_at <= seg_start + timedelta(minutes=20):
                continue
            if wake_at + timedelta(minutes=45) >= wake:
                break
            out.append(FakeSleep(seg_start, wake_at))
            seg_start = wake_at + timedelta(minutes=rng.uniform(5, 25))
        out.append(FakeSleep(seg_start, wake))
        morning = wake
    return out
