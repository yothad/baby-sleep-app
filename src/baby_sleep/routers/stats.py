"""Dashboard stats endpoint: GET /api/babies/{baby_id}/stats?days=7|14|30.

Read-only, so parents and a consultant whose access hasn't ended may see it
(``ReadAccess``); everyone else gets 404. The numbers come from ``sleepstats``
through ``services.stats``; nothing is computed here.
"""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from baby_sleep.deps import DB, ReadAccess
from baby_sleep.schemas import StatsDays, StatsOut
from baby_sleep.services.stats import StatsService

router = APIRouter(prefix="/api/babies/{baby_id}/stats", tags=["stats"])


def get_now() -> datetime:
    """The current time (UTC). A dependency so tests can pin the clock."""
    return datetime.now(UTC)


Now = Annotated[datetime, Depends(get_now)]


@router.get("")
def get_stats(
    db: DB,
    access: ReadAccess,
    now: Now,
    days: Annotated[StatsDays, Query(description="Window length in sleep days")] = StatsDays.WEEK,
) -> StatsOut:
    """Daily rows and the window summary (medians, means, complete-day counts)."""
    return StatsService(db).window(access.baby, days, now)
