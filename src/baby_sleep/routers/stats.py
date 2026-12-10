"""Dashboard stats endpoints: GET /api/babies/{baby_id}/stats?days=7|14|30,
GET /api/babies/{baby_id}/stats/compare (this week vs last week and vs 30 days, #34), and
GET /api/babies/{baby_id}/stats/typical (typical ranges for the baby's age, #33).

Read-only, so parents and a consultant whose access hasn't ended may see it
(``ReadAccess``); everyone else gets 404. The numbers come from ``sleepstats``
through ``services.stats``; nothing is computed here.
"""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from baby_sleep.config import get_settings
from baby_sleep.deps import DB, ReadAccess
from baby_sleep.schemas import StatsCompareOut, StatsDays, StatsOut, StatsTypicalOut
from baby_sleep.services.stats import StatsService
from baby_sleep.services.typical import typical_ranges
from baby_sleep.tuning import TYPICAL_RANGES_IN_PRODUCTION

router = APIRouter(prefix="/api/babies/{baby_id}/stats", tags=["stats"])


def get_now() -> datetime:
    """The current time (UTC). A dependency so tests can pin the clock."""
    return datetime.now(UTC)


Now = Annotated[datetime, Depends(get_now)]


def typical_ranges_shown() -> bool:
    """Whether the typical ranges may be shown (#33): always on the staging app, and in
    production only once Yotam has confirmed the values (``tuning.py``). A dependency so
    tests can switch it."""
    return get_settings().app_variant == "staging" or TYPICAL_RANGES_IN_PRODUCTION


@router.get("")
def get_stats(
    db: DB,
    access: ReadAccess,
    now: Now,
    days: Annotated[StatsDays, Query(description="Window length in sleep days")] = StatsDays.WEEK,
) -> StatsOut:
    """Daily rows and the window summary (medians, means, complete-day counts)."""
    return StatsService(db).window(access.baby, days, now)


@router.get("/compare")
def get_compare(db: DB, access: ReadAccess, now: Now) -> StatsCompareOut:
    """This week vs the previous week and vs the last 30 days, with directions (#34)."""
    return StatsService(db).compare(access.baby, now)


@router.get("/typical")
def get_typical(
    access: ReadAccess, now: Now, shown: Annotated[bool, Depends(typical_ranges_shown)]
) -> StatsTypicalOut:
    """Typical ranges for the baby's age (guidelines and convention, never a target, #33)."""
    return typical_ranges(access.baby, now, shown=shown)
