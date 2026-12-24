"""The demo account (#54): a synthetic "Demo Baby" with a realistic, current log.

Yotam logs in as the demo parent (or the demo consultant) to show the app. The demo
lives on staging (the ``dev`` app and its own Supabase project), never production.
Every morning ``baby-sleep demo-refresh`` (run by ``.github/workflows/demo-refresh.yml``)
brings the log up to last night and keeps a rolling window of days. The window is for
the demo baby only: real families' data is never trimmed.

Safety: the refresh deletes data, so it only ever works on a baby whose ``is_demo``
flag is set; anything else raises ``DemoError`` before a single row is touched.
"""

import random
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, delete, or_, select, true
from sqlalchemy.orm import Session

from baby_sleep.devtools import add_fake_days, ensure_app_user, next_fake_day
from baby_sleep.models import (
    AccountType,
    Baby,
    BabyFeeding,
    BabyMember,
    BabyMilk,
    BabySex,
    Role,
    SleepDailyStats,
    SleepSession,
    User,
)
from baby_sleep.schemas import BabyDetailsIn
from baby_sleep.services.baby_details import BabyDetailsService
from baby_sleep.sleepstats.daily import Interval, label_sleeps, sleep_day_of
from baby_sleep.sleepstats.fake import FAKE_NOTE, Profile
from baby_sleep.sleepstats.rules import RULES
from baby_sleep.sleepstats.store import recompute_all

# Gmail ignores what follows "+", so both land in the app's own inbox.
DEMO_EMAIL = "baby.sleep.log.app+demo@gmail.com"
DEMO_CONSULTANT_EMAIL = "baby.sleep.log.app+demo-consultant@gmail.com"
DEMO_PARENT_NAME = "Demo Parent"
DEMO_CONSULTANT_NAME = "Demo Consultant"
DEMO_BABY = "Demo Baby"
DEMO_AGE_MONTHS = 8.0  # three naps a day, the odd night waking: a typical consultant client
# How many days of log the demo baby keeps. This limits the DEMO BABY ONLY: the refresh
# refuses any baby that isn't is_demo, and nothing in the app trims real families' data.
# 90 days covers the 7/14/30-day windows with room to spare, and stays tiny (~500 rows).
WINDOW_DAYS = 90
# The demo baby's answers to the five baby questions (#455): synthetic, typical of an
# 8-month-old. Set by demo-setup and put back by every refresh, like the log.
DEMO_DETAILS = BabyDetailsIn(
    sex=BabySex.GIRL,
    milk=BabyMilk.BREAST_MILK,
    feeding=BabyFeeding.BOTH,  # breastfed at home, a bottle of breast milk at daycare
    solids=True,
    note="Demo note: sleeps with white noise; goes to daycare two mornings a week.",
)

# How often each kind of day appears. Mostly ordinary days, with the problems a
# consultant would talk about now and then ("the odd bad night").
_DAY_MIX: tuple[tuple[Profile, float], ...] = (
    (Profile.NORMAL, 0.60),
    (Profile.MANY_WAKINGS, 0.12),
    (Profile.SHORT_NAPS, 0.12),
    (Profile.EARLY_WAKING, 0.10),
    (Profile.LATE_BEDTIME, 0.06),
)


class DemoError(RuntimeError):
    """The demo command can't run (no demo baby, or a baby that isn't demo)."""


@dataclass(frozen=True)
class RefreshResult:
    """What one refresh did to one demo baby.

    ``removed`` counts sleeps deleted: older than the window, or logged by hand during a
    demo. ``first_day`` / ``last_day`` are the sleep days now in the log (local dates).
    """

    baby_name: str
    added: int
    removed: int
    first_day: date | None
    last_day: date | None


class DemoService:
    """Creates the demo account's data and refreshes it. Never commits: the caller does."""

    def __init__(self, db: Session, window_days: int = WINDOW_DAYS) -> None:
        if window_days < 1:
            raise ValueError("window_days must be at least 1")
        self.db = db
        self.window_days = window_days

    # ---- setup (once) ------------------------------------------------------------------

    def setup(
        self,
        birth: date,
        parent_auth_id: uuid.UUID | None = None,
        consultant_auth_id: uuid.UUID | None = None,
        with_consultant: bool = True,
    ) -> Baby:
        """Find or create the demo parent, the demo baby (marked ``is_demo``) and,
        optionally, a demo consultant following it with no end date.

        The auth ids link the rows to Supabase Auth logins (None = local testing only).
        Safe to run again: nothing is duplicated.
        """
        _, baby = ensure_app_user(
            self.db, DEMO_EMAIL, DEMO_PARENT_NAME, parent_auth_id, birth, DEMO_BABY, is_demo=True
        )
        baby.is_demo = True  # the demo parent's "Demo Baby" is demo by definition
        BabyDetailsService(self.db).apply(baby, DEMO_DETAILS)
        if with_consultant:
            self._ensure_consultant(baby, consultant_auth_id)
        self.db.flush()
        return baby

    def _ensure_consultant(self, baby: Baby, auth_id: uuid.UUID | None) -> None:
        user = self.db.scalar(select(User).where(User.email == DEMO_CONSULTANT_EMAIL))
        if user is None:
            user = User(
                email=DEMO_CONSULTANT_EMAIL,
                display_name=DEMO_CONSULTANT_NAME,
                account_type=AccountType.CONSULTANT,
            )
            self.db.add(user)
        if auth_id is not None:
            user.auth_id = auth_id
        self.db.flush()
        member = self.db.scalar(
            select(BabyMember).where(BabyMember.baby_id == baby.id, BabyMember.user_id == user.id)
        )
        if member is None:
            # No access_until: the demo consultant keeps access for good.
            self.db.add(BabyMember(baby_id=baby.id, user_id=user.id, role=Role.CONSULTANT))
        self.db.flush()
        self.db.refresh(baby)

    # ---- daily refresh -----------------------------------------------------------------

    def demo_babies(self) -> list[Baby]:
        """Every baby marked as demo (normally exactly one)."""
        return list(self.db.scalars(select(Baby).where(Baby.is_demo.is_(True)).order_by(Baby.id)))

    def day_plan(self, day: date) -> tuple[Profile, int]:
        """The kind of day and the random seed for sleep day ``day``.

        Chosen from the date alone, so every run (and every rerun) makes the same day.
        """
        rng = random.Random(day.toordinal())  # noqa: S311 - fake data, not security
        profiles, weights = zip(*_DAY_MIX, strict=True)
        return rng.choices(profiles, weights=weights)[0], day.toordinal()

    def refresh(
        self, baby: Baby, now: datetime | None = None, from_scratch: bool = False
    ) -> RefreshResult:
        """Bring the demo baby's log up to last night and keep the last ``window_days``.

        Steps: refuse a non-demo baby; delete sleeps logged by hand during a demo (and a
        sleep left running) so each morning starts clean; put the baby's five answers back
        (``DEMO_DETAILS``, #455); delete sleeps older than the
        window; add one generated day at a time up to last night; trim again (see
        ``_trim_before``) and delete stats older than the window; recompute the baby's
        stats once. Running it again the same day changes nothing.

        ``from_scratch`` first deletes ALL of the demo baby's sleeps and stats (generated
        ones too, so edits and deletions made during a demo are undone), then rebuilds
        the whole window. Same guard: a baby that isn't demo is refused before any delete.
        """
        if not baby.is_demo:
            # Checked first, before any delete: this is the one guard for real families.
            raise DemoError(f"{baby.name} ({baby.id}) is not a demo baby; refusing to touch it")
        now = now or datetime.now(UTC)
        tz = ZoneInfo(baby.timezone)
        today = sleep_day_of(now.astimezone(tz), RULES)
        first_kept = today - timedelta(days=self.window_days)

        if from_scratch:
            removed = self._delete_sleeps(baby, true())
            self.db.execute(delete(SleepDailyStats).where(SleepDailyStats.baby_id == baby.id))
        else:
            removed = self._delete_sleeps(
                baby,
                or_(
                    SleepSession.end_at.is_(None),
                    SleepSession.notes.is_(None),
                    SleepSession.notes != FAKE_NOTE,
                ),
            )
        # The answers too: whatever was changed in More → Baby details during a demo goes back.
        BabyDetailsService(self.db).apply(baby, DEMO_DETAILS)
        # Trim before the fill too: after a gap longer than the window the whole old log
        # goes, so the fill starts at the window's first day instead of the old last day.
        removed += self._trim_before(baby, tz, first_kept)
        added = self._fill_to_last_night(baby, today, first_kept, now, tz)
        removed += self._trim_before(baby, tz, first_kept)
        self.db.execute(
            delete(SleepDailyStats).where(
                SleepDailyStats.baby_id == baby.id, SleepDailyStats.date < first_kept
            )
        )
        recompute_all(self.db, baby)
        span = self._logged_days(baby, tz)
        return RefreshResult(
            baby_name=baby.name,
            added=added,
            removed=removed,
            first_day=span[0] if span else None,
            last_day=span[1] if span else None,
        )

    def _trim_before(self, baby: Baby, tz: ZoneInfo, first_kept: date) -> int:
        """Delete every sleep whose sleep day is before ``first_kept``. Returns how many.

        Repeated until nothing is left to delete, because a sleep's day can change once
        the sleeps before it are gone (#180): an early-morning nap at 06:30 on
        ``first_kept`` is a nap only because last night came before it (rule 4a). Delete
        that night and the same sleep becomes a short "night" of the day before, which
        would leave a stray day (and its stats) just outside the window. Runs again after
        the fill, so the first day of a fresh build is trimmed the same way.
        """
        removed = 0
        while True:  # each round deletes at least one sleep, so this ends
            days = self._day_of_each_sleep(baby, tz)
            too_old = [sid for sid, d in days.items() if d < first_kept]
            if not too_old:
                return removed
            removed += self._delete_sleeps(baby, SleepSession.id.in_(too_old))

    def _delete_sleeps(self, baby: Baby, condition: ColumnElement[bool]) -> int:
        """Delete this baby's sleeps matching ``condition``. Returns how many."""
        ids = list(
            self.db.scalars(
                select(SleepSession.id).where(SleepSession.baby_id == baby.id, condition)
            )
        )
        if ids:
            self.db.execute(delete(SleepSession).where(SleepSession.id.in_(ids)))
            self.db.flush()
        return len(ids)

    def _fill_to_last_night(
        self, baby: Baby, today: date, first_kept: date, now: datetime, tz: ZoneInfo
    ) -> int:
        """Add generated days, one at a time (each with its own kind of day), until the
        log reaches last night. Returns the number of sleeps added."""
        user = self._parent(baby)
        added = 0
        for _ in range(self.window_days + 1):  # at most the whole window; never loops forever
            resume = next_fake_day(self.db, baby)
            if resume is None:
                day = first_kept
                # Empty log: add_fake_days starts "yesterday" relative to the `now` it gets,
                # so pretend it is noon on the day after `day` (never later than now).
                day_now = min(now, datetime.combine(day + timedelta(days=1), time(12), tzinfo=tz))
            else:
                day, day_now = resume[0], now
            if day >= today:  # last night is already logged
                break
            profile, seed = self.day_plan(day)
            n, _, _ = add_fake_days(
                self.db,
                baby,
                user,
                1,
                profile,
                seed,
                now=day_now,
                recompute=False,
                # A day whose night hasn't ended yet is left out whole; a later run adds
                # it (same date, same seed, so the same sleeps).
                whole_days_only=True,
            )
            if n == 0:
                break
            added += n
        return added

    def _parent(self, baby: Baby) -> User:
        """The demo parent, recorded as the author of the generated sleeps."""
        for m in baby.members:
            if m.role == Role.PARENT:
                return m.user
        raise DemoError(f"{baby.name} has no parent; run `baby-sleep demo-setup` first")

    def _day_of_each_sleep(self, baby: Baby, tz: ZoneInfo) -> dict[uuid.UUID, date]:
        """The sleep day each finished sleep belongs to, by the app's own rules
        (docs/SLEEP_METRICS.md): a night segment belongs to the evening it started on,
        even after a waking past 04:00; a nap to the day it starts on. Trimming by this
        removes whole nights, never leaving half a night at the start of the window."""
        rows = list(
            self.db.scalars(
                select(SleepSession).where(
                    SleepSession.baby_id == baby.id, SleepSession.end_at.is_not(None)
                )
            )
        )
        ivs = [Interval(r.start_at, r.end_at) for r in rows if r.end_at is not None]
        labels = label_sleeps(ivs, tz, RULES)  # the one day rule (#14)
        return {r.id: labels[iv].sleep_day for r, iv in zip(rows, ivs, strict=True)}

    def _logged_days(self, baby: Baby, tz: ZoneInfo) -> tuple[date, date] | None:
        days = self._day_of_each_sleep(baby, tz).values()
        return (min(days), max(days)) if days else None
