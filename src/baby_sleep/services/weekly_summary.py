"""The weekly summary a consultant or parent can share (#23): this week vs the week before.

Nothing here computes a sleep number. The two weeks are ``sleepstats.summarize()`` windows
over the same daily rows ``GET /stats`` and ``GET /stats/compare`` read, ending with the
same last completed night (``find_last_night``), and the plain-words changes are
``compare_week``'s own. So this page, the main-screen card, the trends screen and the
chatbot always show the same numbers for the same days.

What it adds is the week's comments: those on a sleep of the week's sleep days (the
sleep's day comes from ``label_sleeps`` via ``sleep_labels``, never a second day rule) and
the general notes written during those days (07:00 on the first day to 07:00 after the
last night, SLEEP_METRICS §1).
"""

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from baby_sleep.deps import BabyAccess
from baby_sleep.models import Comment, SleepSession
from baby_sleep.schemas import StatsSummaryOut, WeeklyCommentOut, WeeklySummaryOut
from baby_sleep.services.comments import comment_out, comments_query
from baby_sleep.services.sleep import sleep_labels
from baby_sleep.sleepstats.compare import MONTH, WEEK, compare_week
from baby_sleep.sleepstats.daily import sleep_day_of
from baby_sleep.sleepstats.rules import RULES
from baby_sleep.sleepstats.store import find_last_night, load_daily
from baby_sleep.sleepstats.windows import WindowSummary, summarize
from baby_sleep.tuning import WEEKLY_COMMENTS_MAX


def _summary_out(w: WindowSummary) -> StatsSummaryOut:
    return StatsSummaryOut.model_validate(w.model_dump())


class WeeklySummaryService:
    """Builds ``WeeklySummaryOut`` for one baby, as seen by one member (``access``)."""

    def __init__(self, db: Session, access: BabyAccess) -> None:
        self.db = db
        self.access = access
        self.baby = access.baby
        self.tz = ZoneInfo(self.baby.timezone)

    def build(self, now: datetime) -> WeeklySummaryOut:
        """This week (the 7 sleep days ending with the last completed night, as of ``now``,
        UTC) and the week before; empty until there is a completed night."""
        end = find_last_night(self.db, self.baby, now)
        if end is None:
            return WeeklySummaryOut(
                this_week=None, previous_week=None, changes=None, comments=[], more_comments=0
            )
        # The 30 days /stats/compare loads, so its comparison is rebuilt from the same rows.
        rows = load_daily(self.db, self.baby.id, end - timedelta(days=MONTH - 1), end)
        this_week = summarize(rows, end, WEEK)
        previous = summarize(rows, end - timedelta(days=WEEK), WEEK)
        vs_last = next(
            c for c in compare_week(rows, end).comparisons if c.against == "previous_week"
        )
        comments = self.comments(this_week.start, this_week.end, now)
        # The newest WEEKLY_COMMENTS_MAX only (still oldest first); the page says how many more.
        shown = comments[-WEEKLY_COMMENTS_MAX:] if WEEKLY_COMMENTS_MAX else []
        return WeeklySummaryOut(
            this_week=_summary_out(this_week),
            previous_week=_summary_out(previous),
            changes=vs_last,
            comments=shown,
            more_comments=len(comments) - len(shown),
        )

    def _local(self, d: date, t: time) -> datetime:
        return datetime.combine(d, t, tzinfo=self.tz).astimezone(UTC)

    def comments(self, first: date, last: date, now: datetime) -> list[WeeklyCommentOut]:
        """The comments of sleep days ``first``..``last``, oldest day first, then by time."""
        day_start = self._local(first, RULES.night_end)
        day_end = self._local(last + timedelta(days=1), RULES.night_end)
        # Sleeps that can belong to these days: from the first day's early-morning naps
        # (from 04:00, SLEEP_METRICS §2 rule 4a) to the end of the last night's window.
        # Their days are then decided by the one day rule, below.
        earliest = self._local(first, RULES.early_nap_from)
        on_sleeps = self.db.execute(
            comments_query(self.baby.id)
            .add_columns(SleepSession)
            .join(SleepSession, SleepSession.id == Comment.sleep_session_id)
            .where(SleepSession.start_at >= earliest, SleepSession.start_at < day_end)
        ).all()
        general = self.db.execute(
            comments_query(self.baby.id).where(
                Comment.sleep_session_id.is_(None),
                Comment.created_at >= day_start,
                Comment.created_at < day_end,
            )
        ).all()

        labels = sleep_labels(
            self.db, self.baby, list({s.id: s for *_, s in on_sleeps}.values()), now
        )
        me = self.access.user.id
        out: list[WeeklyCommentOut] = []
        for c, author, role, sleep in on_sleeps:
            label = labels[sleep.id]
            if first <= label.sleep_day <= last:
                base = comment_out(c, author, role, me)
                out.append(
                    WeeklyCommentOut(
                        **base.model_dump(), sleep_day=label.sleep_day, night=label.night
                    )
                )
        for c, author, role in general:
            day = sleep_day_of(c.created_at.astimezone(self.tz), RULES)
            base = comment_out(c, author, role, me)
            out.append(WeeklyCommentOut(**base.model_dump(), sleep_day=day, night=None))
        out.sort(key=lambda x: (x.sleep_day, x.created_at))
        return out
