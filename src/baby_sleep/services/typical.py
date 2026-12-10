"""Typical ranges for the baby's age, for the trends screen (#33).

The values are the chatbot track's reference data, ``planning/data/age_bands.json``, read
through ``planning.rules.band_for``; this module only picks the band for the baby's age and
reshapes it for the screen (hours of sleep become minutes, like every other duration the
app shows). It never edits that file and defines no sleep number of its own.

The baby's age is counted in completed months on the baby's local date, exactly as the
automatic stop counts it (``auto_stop.age_in_months``), so a baby born on 10 Mar is 4
months old from 10 Jul. The bands' edges are whole months, so completed months pick the
same band as a fractional age would.

The caller decides whether the ranges are shown at all (``shown``): always on staging, and
in production while ``tuning.TYPICAL_RANGES_IN_PRODUCTION`` is on. Bands are shown as the
file has them, whatever their ``needs_review`` says (Yotam, 10 Dec: show them now; the
values are validated in #215). The file belongs to the chatbot track, so a change to its
values changes what parents see (DEVELOPMENT.md §2).
"""

from datetime import datetime

from baby_sleep.models import Baby
from baby_sleep.planning.contracts import AgeBand
from baby_sleep.planning.rules import band_for
from baby_sleep.schemas import MinMaxOut, StatsTypicalOut, TypicalRangeOut
from baby_sleep.services.auto_stop import age_in_months


def _whole(x: float) -> int | float:
    """2.0 -> 2, so whole numbers read as whole numbers in the API (QA note D)."""
    return int(x) if float(x).is_integer() else x


def range_out(band: AgeBand) -> TypicalRangeOut:
    """One age band in the API's shape: total sleep in minutes, bedtimes as local times."""
    return TypicalRangeOut(
        band_id=band.id,
        min_months=round(band.min_months),
        max_months=round(band.max_months),
        total_sleep_min=MinMaxOut(
            min=round(band.total_sleep_hours.min * 60), max=round(band.total_sleep_hours.max * 60)
        ),
        total_sleep_evidence=band.total_sleep_evidence.value,
        bedtime_from=band.bedtime_range[0],
        bedtime_to=band.bedtime_range[1],
        naps_per_day=MinMaxOut(
            min=_whole(band.naps_per_day.min), max=_whole(band.naps_per_day.max)
        ),
        schedule_evidence=band.schedule_evidence.value,
        needs_review=band.needs_review,
    )


def typical_ranges(baby: Baby, now: datetime, *, shown: bool) -> StatsTypicalOut:
    """The typical ranges for ``baby``'s age as of ``now`` (UTC).

    ``range`` is None when ``shown`` is False, when the baby has no birth date, or when no
    band covers the age (older than the oldest band): the nearest band's values, written
    for another age, would mislead.
    """
    months = age_in_months(baby, now)
    if months is None or not shown:
        return StatsTypicalOut(age_months=months, range=None)
    try:
        band = band_for(months)
    except ValueError:  # no band covers this age
        return StatsTypicalOut(age_months=months, range=None)
    return StatsTypicalOut(age_months=months, range=range_out(band))
