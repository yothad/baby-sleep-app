"""Questions the main screen asks a parent about the log (#30).

Three questions, asked when a parent opens the app (or comes back to it), one at a time, in
this order:

1. **"Was this right?" after an automatic stop** (#29 stopped a forgotten sleep at its age
   limit, so its end is a guess): the oldest ``auto_limit`` sleep of the last
   ``REVIEW_AUTO_STOP_LOOKBACK_DAYS`` that nobody has answered about (``reviewed_at`` NULL).
   Answers: "That's right", a wake-up time, or "Still asleep" (reopens it; see
   ``sleep.reopen_session``).
2. **"No night sleep logged for last night"** (Yotam, 6 Dec): in the morning (07:00 until
   ``MISSING_NIGHT_ASK_UNTIL``), when last night's sleep day has no night sleep, or its first
   night sleep starts at 04:00 or later (rule 4a would then read a forgotten night as a very
   late bedtime). Only for a family that logs nights: one of the
   ``MISSING_NIGHT_RECENT_NIGHTS_DAYS`` sleep days before has a night logged (so not for a
   new log, a log of naps only, or a family that stopped logging).
3. **"Did you forget to log a sleep?"**: no sleep running, and the baby has been awake since
   the last logged sleep for longer than the age band's limit
   (``FORGOT_SLEEP_AWAKE_LIMITS``), but not longer than ``FORGOT_SLEEP_MAX_GAP_MIN``.

Whoever answers first (either parent) resolves it for both: question 1 is stored on the
sleep (``reviewed_at``), questions 2 and 3 as a ``prompt_dismissals`` row per gap, whatever
the answer. "No, skip" on question 2 also answers question 3 when the time awake started
before that night ended, so a parent who says the night is right isn't asked about the same
gap again at once. "Still asleep" is offered and accepted only within
``STILL_ASLEEP_WINDOW_MIN`` of the automatic stop: later, it would make a sleep of hours or
days (#157's reason for refusing a reopen past the limit).

Sleep days, night and nap come from ``sleepstats`` (docs/SLEEP_METRICS.md §1-2), never a
second definition. Prompts are for parents only: the router never asks a consultant, and a
consultant can't answer (WriteAccess).
"""

import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Final
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from baby_sleep.models import (
    Baby,
    EndReason,
    PromptDismissal,
    PromptKind,
    SleepSession,
    User,
)
from baby_sleep.schemas import GapAnswer, ReviewAnswer, SleepOut, SleepPromptOut
from baby_sleep.services.auto_stop import age_band_row, age_in_months
from baby_sleep.services.sleep import (
    SleepError,
    add_manual,
    get_last_finished,
    get_open_session,
    reopen_refusal,
    reopen_session,
    sleep_labels,
    update_session,
)
from baby_sleep.sleepstats.daily import night_window, sleep_day_of
from baby_sleep.sleepstats.rules import RULES
from baby_sleep.tuning import (
    FORGOT_SLEEP_AWAKE_LIMITS,
    FORGOT_SLEEP_MAX_GAP_MIN,
    FORGOT_SLEEP_NO_AGE,
    MISSING_NIGHT_ASK_UNTIL,
    MISSING_NIGHT_RECENT_NIGHTS_DAYS,
    REVIEW_AUTO_STOP_LOOKBACK_DAYS,
    STILL_ASLEEP_WINDOW_MIN,
)

# The answer to a question that the other parent has answered meanwhile, or that no longer
# applies (the log changed): 409, and the app just closes the question.
ALREADY_ANSWERED = "This question has already been answered"
# An answer about an automatic stop older than the lookback (``REVIEW_AUTO_STOP_LOOKBACK_DAYS``),
# which nobody answered (the sheet was left open, #245): 409 with its own code, so the app
# says "too long ago" instead of "answered on another phone". No number of days: it's tunable.
REVIEW_TOO_OLD = "This automatic stop is too long ago to answer; edit the sleep in the log instead"
REVIEW_TOO_OLD_CODE: Final = "review_too_old"
# "Still asleep" answered too long after the automatic stop (``STILL_ASLEEP_WINDOW_MIN``).
TOO_LATE_TO_REOPEN = "Too long since the automatic stop to reopen it; set the wake-up time instead"


class PromptNotFound(Exception):
    """The sleep named in an answer isn't this baby's (the router answers 404)."""


def _review_since(now: datetime) -> datetime:
    """The oldest automatic stop "Was this right?" asks about (lookback in tuning.py)."""
    return now - timedelta(days=REVIEW_AUTO_STOP_LOOKBACK_DAYS)


def _still_asleep_in_time(sleep: SleepSession, now: datetime) -> bool:
    """Whether "Still asleep" may still reopen ``sleep``: at most ``STILL_ASLEEP_WINDOW_MIN``
    after its automatic stop. Later, the baby has surely woken up in between (a reopen
    would make one sleep of hours or days); the parent sets the wake-up time instead."""
    return sleep.end_at is not None and now - sleep.end_at <= timedelta(
        minutes=STILL_ASLEEP_WINDOW_MIN
    )


def _minute(at: datetime) -> datetime:
    """``at`` without seconds: the pickers on the phone have whole minutes."""
    return at.replace(second=0, microsecond=0)


def forgot_sleep_limit(months: int | None) -> timedelta:
    """How long a baby ``months`` old (completed months; None = no birth date) may be awake
    before "Did you forget to log a sleep?" (``tuning.FORGOT_SLEEP_AWAKE_LIMITS``)."""
    if months is None:
        return timedelta(minutes=FORGOT_SLEEP_NO_AGE)
    return timedelta(minutes=age_band_row(FORGOT_SLEEP_AWAKE_LIMITS, months)[1])


def awake_too_long(awake: timedelta, months: int | None) -> bool:
    """The "implausible awake time" check: whether a baby ``months`` old (completed months;
    None = no birth date) awake for ``awake`` probably had a sleep that wasn't logged.

    Longer than the age band's limit (``forgot_sleep_limit``), but not longer than
    ``FORGOT_SLEEP_MAX_GAP_MIN``: beyond that nobody was logging, it's not a forgotten tap.
    One rule for "Did you forget to log a sleep?" (#30) and the dashboard's data-quality
    hints (#36), so the two never disagree about what is too long."""
    return forgot_sleep_limit(months) < awake <= timedelta(minutes=FORGOT_SLEEP_MAX_GAP_MIN)


class PromptService:
    """Finds the question to ask about one baby's log, and records the answers."""

    def __init__(self, db: Session, baby: Baby) -> None:
        self.db = db
        self.baby = baby
        self.tz = ZoneInfo(baby.timezone)

    # ---------- which question now ----------

    def current(self, now: datetime) -> SleepPromptOut | None:
        """The one question to ask a parent now (UTC), in the order of the module
        docstring, or None."""
        return self.review(now) or self.missing_night(now) or self.forgot_sleep(now)

    def review(self, now: datetime) -> SleepPromptOut | None:
        """Question 1: the oldest unanswered automatic stop of the last few days."""
        since = _review_since(now)
        sleep = self.db.scalar(
            select(SleepSession)
            .where(
                SleepSession.baby_id == self.baby.id,
                SleepSession.end_reason == EndReason.AUTO_LIMIT,
                SleepSession.reviewed_at.is_(None),
                SleepSession.end_at >= since,
            )
            .order_by(SleepSession.start_at)
            .limit(1)
        )
        if sleep is None:
            return None
        label = sleep_labels(self.db, self.baby, [sleep], now=now)[sleep.id]
        # "Still asleep" reopens the sleep: offered only soon after the stop (the answer's
        # own check) and when the reopen would accept it. ``reopen_refusal`` with the
        # answer's time is the exact check ``reopen_session`` makes for this answer, so the
        # button and the server never disagree and the reopen rule lives in one place.
        can_reopen = (
            _still_asleep_in_time(sleep, now)
            and reopen_refusal(self.db, self.baby, sleep, still_asleep_at=now) is None
        )
        return SleepPromptOut(
            kind=PromptKind.REVIEW_AUTO_STOP,
            gap_key=str(sleep.id),
            sleep=SleepOut.model_validate(sleep),
            night=label.night,
            can_still_asleep=can_reopen,
            stopped_on=self._earlier_day(sleep.end_at, now),
            started_on=self._earlier_day(sleep.start_at, now),
        )

    def _earlier_day(self, at: datetime | None, now: datetime) -> date | None:
        """The baby's local date of ``at`` when the question should name it, else None (#196).

        Beside a sleep running now, "We stopped Mia's nap at 13:00" reads as today's nap.
        The day is left out only when ``at`` is plainly recent: on today's date (06:30 this
        morning) or in the current sleep day (13:00 yesterday, asked at 02:00 tonight, is
        still the same day by the 07:00 cut, docs/SLEEP_METRICS.md §1). ``at`` is None only
        for an open sleep, which this question never asks about (typed so for the model).
        """
        if at is None:
            return None
        local, local_now = at.astimezone(self.tz), now.astimezone(self.tz)
        if local.date() == local_now.date() or sleep_day_of(local) == sleep_day_of(local_now):
            return None
        return local.date()

    def missing_night(self, now: datetime) -> SleepPromptOut | None:
        """Question 2, in the morning only: last night has no night sleep logged."""
        local = now.astimezone(self.tz)
        if not (RULES.night_end <= local.time() < time.fromisoformat(MISSING_NIGHT_ASK_UNTIL)):
            return None
        return self._missing_night_of(local.date() - timedelta(days=1), now)

    def _missing_night_of(self, day: date, now: datetime) -> SleepPromptOut | None:
        """Question 2 for sleep day ``day`` (its night ran 19:00 ``day`` to 07:00 the next
        morning), whatever the clock says, or None if that night is logged, was already
        answered, or the baby's log starts after it."""
        if self._dismissed(PromptKind.MISSING_NIGHT, day.isoformat()):
            return None
        w_start, w_end = night_window(day, self.tz)
        if not self._logs_nights_before(day, now):
            return None  # a new log, naps only, or not logging lately: nothing was forgotten
        # Every sleep that could be part of that night: from 17:00 (a catnap can start the
        # night, rule 3; earlier starts are naps, rule 5) to the end of the window.
        evening = datetime.combine(day, RULES.nap_if_starts_before, tzinfo=self.tz)
        rows = list(
            self.db.scalars(
                select(SleepSession).where(
                    SleepSession.baby_id == self.baby.id,
                    SleepSession.start_at >= evening.astimezone(UTC),
                    SleepSession.start_at < w_end,
                )
            )
        )
        labels = sleep_labels(self.db, self.baby, rows, now=now)
        nights = [r for r in rows if labels[r.id].night and labels[r.id].sleep_day == day]
        late = datetime.combine(day + timedelta(days=1), RULES.early_nap_from, tzinfo=self.tz)
        if nights and min(r.start_at for r in nights) < late.astimezone(UTC):
            return None
        start, end = self._free_span(w_start, w_end, now)
        return SleepPromptOut(
            kind=PromptKind.MISSING_NIGHT,
            gap_key=day.isoformat(),
            night_date=day,
            suggested_start=start,
            suggested_end=end,
        )

    def _logs_nights_before(self, day: date, now: datetime) -> bool:
        """Whether a night sleep is logged for one of the ``MISSING_NIGHT_RECENT_NIGHTS_DAYS``
        sleep days before ``day`` (labels from sleepstats)."""
        first = day - timedelta(days=MISSING_NIGHT_RECENT_NIGHTS_DAYS)
        lo, _ = night_window(first, self.tz)
        hi, _ = night_window(day, self.tz)
        evening = datetime.combine(first, RULES.nap_if_starts_before, tzinfo=self.tz)
        rows = list(
            self.db.scalars(
                select(SleepSession).where(
                    SleepSession.baby_id == self.baby.id,
                    SleepSession.start_at >= min(lo, evening.astimezone(UTC)),
                    SleepSession.start_at < hi,
                )
            )
        )
        labels = sleep_labels(self.db, self.baby, rows, now=now)
        return any(lab.night and first <= lab.sleep_day < day for lab in labels.values())

    def _free_span(
        self, start: datetime, end: datetime, now: datetime
    ) -> tuple[datetime | None, datetime | None]:
        """A prefill for "Add it" inside [start, end): moved past a sleep that ends after
        ``start`` and cut at the next sleep and at now (whole minutes). (None, None) when
        nothing is free; the phone then fills its own default and the server checks."""
        before = self.db.scalar(
            select(SleepSession.end_at)
            .where(
                SleepSession.baby_id == self.baby.id,
                SleepSession.start_at < start,
                SleepSession.end_at > start,
            )
            .order_by(SleepSession.end_at.desc())
            .limit(1)
        )
        start = max(start, before) if before else start
        after = self.db.scalar(
            select(SleepSession.start_at)
            .where(SleepSession.baby_id == self.baby.id, SleepSession.start_at >= start)
            .order_by(SleepSession.start_at)
            .limit(1)
        )
        end = min(end, after, now) if after else min(end, now)
        start, end = _minute(start + timedelta(seconds=59)), _minute(end)
        return (start, end) if end > start else (None, None)

    def forgot_sleep(self, now: datetime) -> SleepPromptOut | None:
        """Question 3: awake much longer than usual for the age, with no sleep running."""
        last = self._current_gap()
        if last is None or last.end_at is None:
            return None
        months = age_in_months(self.baby, now)
        if not awake_too_long(now - last.end_at, months):
            return None
        limit = forgot_sleep_limit(months)
        if self._dismissed(PromptKind.FORGOT_SLEEP, str(last.id)):
            return None
        # Prefill: half the limit after the wake-up (about a usual wake window, since the
        # limit is about twice that) until now. The parent moves both to what happened.
        start = _minute(last.end_at + limit / 2)
        return SleepPromptOut(
            kind=PromptKind.FORGOT_SLEEP,
            gap_key=str(last.id),
            awake_since=last.end_at,
            suggested_start=start,
            suggested_end=_minute(now),
        )

    def _current_gap(self) -> SleepSession | None:
        """The sleep the baby has been awake since, or None while a sleep is running (or
        nothing is logged)."""
        if get_open_session(self.db, self.baby.id) is not None:
            return None
        return get_last_finished(self.db, self.baby.id)

    def _dismissed(self, kind: PromptKind, gap_key: str) -> bool:
        found = self.db.scalar(
            select(PromptDismissal.id).where(
                PromptDismissal.baby_id == self.baby.id,
                PromptDismissal.kind == kind,
                PromptDismissal.gap_key == gap_key,
            )
        )
        return found is not None

    # ---------- answers ----------

    def answer_review(self, user: User, body: ReviewAnswer, now: datetime) -> None:
        """Record the answer to "Was this right?" (question 1).

        The sleep is read again under a row lock, so two parents answering at once can't
        both change it: the second gets ``ALREADY_ANSWERED`` (409). A wake-up time goes
        through the normal edit (its checks, ``end_reason`` becomes manual and the stats are
        rebuilt); "Still asleep" through the reopen. Raises ``PromptNotFound`` for a sleep
        that isn't this baby's and ``SleepError`` (409) when the change is refused.
        """
        sleep = self.db.get(
            SleepSession, body.sleep_id, with_for_update=True, populate_existing=True
        )
        if sleep is None or sleep.baby_id != self.baby.id:
            raise PromptNotFound
        if (
            sleep.end_reason != EndReason.AUTO_LIMIT
            or sleep.reviewed_at is not None
            or sleep.end_at is None
        ):
            raise SleepError(ALREADY_ANSWERED)
        # Checked second: a stop both answered and too old says "already answered", the true
        # reason. One older than the lookback is never asked about, so its answer is refused.
        if sleep.end_at < _review_since(now):
            raise SleepError(REVIEW_TOO_OLD, REVIEW_TOO_OLD_CODE)
        if body.answer == "still_asleep":
            if not _still_asleep_in_time(sleep, now):
                raise SleepError(TOO_LATE_TO_REOPEN)
            reopen_session(self.db, sleep, still_asleep_at=now)
            return
        sleep.reviewed_at = now
        if body.answer == "woke_at":
            # Saved with the edit in one commit; a refused edit saves nothing.
            update_session(self.db, sleep, None, body.woke_at, None)
            return
        self.db.commit()

    def answer_gap(self, kind: PromptKind, user: User, body: GapAnswer, now: datetime) -> None:
        """Record the answer to question 2 (``missing_night``) or 3 (``forgot_sleep``).

        The question must still be the one asked (``gap_key``): otherwise the other parent
        answered first or the log changed meanwhile, and ``ALREADY_ANSWERED`` is raised
        (409) without adding anything. "Add it" adds the sleep like a sleep added by hand
        (its overlap check included), then marks the question answered.
        """
        if not self._still_open(kind, body.gap_key, now):
            raise SleepError(ALREADY_ANSWERED)
        if body.sleep is not None:  # answer "add" (GapAnswer allows a sleep only then)
            # The "answered" row first, then the sleep, in one transaction (add_manual
            # commits both): when both parents tap "Add it" at once, the second one's row
            # hits the unique constraint (on Postgres it waits for the first to commit) and
            # gets 409, so the sleep isn't saved twice (QA on #179, #155).
            self._dismiss(kind, body.gap_key, user, now, commit=False)
            s = body.sleep
            add_manual(
                self.db, self.baby, user, s.start_at, s.end_at, s.notes, tags=s.tag_changes()
            )
            return
        gap = self._current_gap() if kind == PromptKind.MISSING_NIGHT else None
        self._dismiss(kind, body.gap_key, user, now)
        if gap is not None and gap.end_at is not None:
            # "The night is right as it is" also covers the time awake around it, but only
            # if that time awake started before the night ended (not after a morning nap).
            _, night_end = night_window(date.fromisoformat(body.gap_key), self.tz)
            if gap.end_at < night_end:
                self._dismiss(PromptKind.FORGOT_SLEEP, str(gap.id), user, now, quiet=True)

    def _still_open(self, kind: PromptKind, gap_key: str, now: datetime) -> bool:
        """Whether question ``kind`` about ``gap_key`` is still unanswered and still true
        of the log. The clock's limits (the morning, the age limit) aren't checked again:
        a question shown at 11:59 may be answered at 12:01."""
        if kind == PromptKind.MISSING_NIGHT:
            yesterday = now.astimezone(self.tz).date() - timedelta(days=1)
            return gap_key == yesterday.isoformat() and (
                self._missing_night_of(yesterday, now) is not None
            )
        gap = self._current_gap()
        return (
            gap is not None
            and str(gap.id) == gap_key
            and not self._dismissed(PromptKind.FORGOT_SLEEP, gap_key)
        )

    def _dismiss(
        self,
        kind: PromptKind,
        gap_key: str,
        user: User,
        now: datetime,
        quiet: bool = False,
        commit: bool = True,
    ) -> None:
        """Save "answered" for this baby, kind and gap. A second answer to the same question
        (the other parent, at the same moment) hits the unique constraint: ``ALREADY_ANSWERED``,
        or nothing when ``quiet``. ``commit=False``: only written (flushed), so it is
        committed with what the caller saves next, or rolled back with it."""
        self.db.add(
            PromptDismissal(
                id=uuid.uuid4(),
                baby_id=self.baby.id,
                kind=kind,
                gap_key=gap_key,
                dismissed_by_id=user.id,
                dismissed_at=now,
            )
        )
        try:
            if commit:
                self.db.commit()
            else:
                self.db.flush()
        except IntegrityError as e:
            self.db.rollback()
            if not quiet:
                raise SleepError(ALREADY_ANSWERED) from e
