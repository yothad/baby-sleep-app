"""Dashboard stats: read what ``sleepstats`` already computed for one baby and window.

This service never computes a sleep number itself. The summary comes from
``sleepstats.store.window_summaries`` (which calls ``summarize()``), and the daily rows
from ``sleep_daily_stats`` via ``load_daily``, so the dashboards, the chatbot and the
definitions in docs/SLEEP_METRICS.md can't drift apart.
"""

from datetime import datetime

from sqlalchemy.orm import Session

from baby_sleep.models import Baby
from baby_sleep.schemas import StatsDayOut, StatsDays, StatsOut, StatsSummaryOut
from baby_sleep.sleepstats.store import load_daily, window_summaries


class StatsService:
    """Builds the stats responses for the dashboards (#31 and the slices after it)."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def window(self, baby: Baby, days: StatsDays, now: datetime) -> StatsOut:
        """Summary plus daily rows for the ``days`` sleep days ending with the last
        completed night (as of ``now``, UTC). Empty until there is a completed night."""
        # All the standard windows at once, exactly as the chatbot asks for them, so both
        # always see the same numbers for the same window.
        summary = next((w for w in window_summaries(self.db, baby, now) if w.days == days), None)
        if summary is None:
            return StatsOut(days=days, summary=None, daily=[])
        rows = load_daily(self.db, baby.id, summary.start, summary.end)
        return StatsOut(
            days=days,
            summary=StatsSummaryOut.model_validate(summary.model_dump()),
            daily=[StatsDayOut.model_validate(r.model_dump()) for r in rows],
        )
