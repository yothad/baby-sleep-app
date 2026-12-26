"""Questions about the log when a parent opens the app (#30).

* **Which question** (``services/prompts.py``, with the clock pinned): "Was this right?"
  for an unanswered automatic stop of the last days, oldest first; "No night sleep logged"
  in the morning when last night has no night sleep (or only from 04:00, rule 4a); "Did you
  forget to log a sleep?" when awake longer than the age band's limit. One at a time, in
  that order; answered questions never come back.
* **Answers through the API:** that's right / woke up at / still asleep; add it / no.
  Whoever answers first resolves it for both parents; a second answer gets 409.
* **"Still asleep"** after an automatic stop reopens the sleep (the plain reopen refuses it
  since #157) and the automatic stop counts again from the answer
  (``STILL_ASLEEP_EXTRA_MIN``); a new automatic stop is asked about again.
* **Consultants** never get a question, never close a sleep by reading, and can't answer.

Synthetic babies only. Runs on SQLite, and on Postgres with TEST_DATABASE_URL.
"""

import os
import threading
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from baby_sleep.models import (
    Baby,
    EndReason,
    PromptDismissal,
    PromptKind,
    SleepSession,
    SleepSource,
    User,
)
from baby_sleep.routers.stats import get_now
from baby_sleep.schemas import GapAnswer
from baby_sleep.services import auto_stop
from baby_sleep.services.auto_stop import auto_stop_at, close_overdue
from baby_sleep.services.prompts import (
    ALREADY_ANSWERED,
    REVIEW_TOO_OLD,
    TOO_LATE_TO_REOPEN,
    PromptService,
    forgot_sleep_limit,
)
from baby_sleep.services.sleep import END_IN_FUTURE, OVERLAPS, WAKE_BEFORE_START, SleepError
from baby_sleep.tuning import (
    FORGOT_SLEEP_AWAKE_LIMITS,
    FORGOT_SLEEP_NO_AGE,
    MISSING_NIGHT_RECENT_NIGHTS_DAYS,
    REVIEW_AUTO_STOP_LOOKBACK_DAYS,
    STILL_ASLEEP_EXTRA_MIN,
    STILL_ASLEEP_WINDOW_MIN,
)
from tests.conftest import World, assert_stats_match_recompute
from tests.helpers import born_months_before
from tests.helpers import sleep_row as _row

TZ = ZoneInfo("Asia/Jerusalem")
H = timedelta(hours=1)
M = timedelta(minutes=1)
# Days well in the past, so every pinned "now" is before the real clock (the server refuses
# future times by its own clock).
D = datetime.now(TZ).date() - timedelta(days=4)


def at(d: date, hh: int, mm: int = 0) -> datetime:
    """``hh:mm`` on day ``d`` in Israel, as UTC."""
    return datetime.combine(d, time(hh, mm), tzinfo=TZ).astimezone(UTC)


# ---------- the service, with the clock pinned ----------


@pytest.fixture
def db(db_session_factory: sessionmaker[Session]) -> Iterator[Session]:
    with db_session_factory() as s:
        yield s


def _baby(db: Session, months: int | None = 9) -> Baby:
    birth = born_months_before(D, months) if months is not None else None
    baby = Baby(name="Synthetic", timezone=str(TZ), birth_date=birth)
    db.add(baby)
    db.flush()
    return baby


def _sleep(
    db: Session,
    baby: Baby,
    start: datetime,
    end: datetime | None,
    reason: EndReason | None = None,
) -> SleepSession:
    s = SleepSession(
        baby_id=baby.id, start_at=start, end_at=end, source=SleepSource.BUTTON, end_reason=reason
    )
    db.add(s)
    db.flush()
    return s


def _kind(db: Session, baby: Baby, now: datetime) -> PromptKind | None:
    p = PromptService(db, baby).current(now)
    return p.kind if p else None


def test_forgot_sleep_limit_per_age_band() -> None:
    starts = [row[0] for row in FORGOT_SLEEP_AWAKE_LIMITS]
    assert starts[0] == 0 and starts == sorted(starts) and len(set(starts)) == len(starts)
    assert max(row[1] for row in FORGOT_SLEEP_AWAKE_LIMITS) == FORGOT_SLEEP_NO_AGE
    assert forgot_sleep_limit(0) == 3 * H
    assert forgot_sleep_limit(3) == 3 * H
    assert forgot_sleep_limit(4) == 4.5 * H
    assert forgot_sleep_limit(9) == 5.5 * H
    assert forgot_sleep_limit(12) == 6.5 * H
    assert forgot_sleep_limit(40) == 7.5 * H
    assert forgot_sleep_limit(None) == 7.5 * H


def test_review_asks_about_the_oldest_unanswered_automatic_stop(db: Session) -> None:
    baby = _baby(db)
    now = at(D, 16)
    _sleep(db, baby, at(D - timedelta(days=1), 19), at(D, 6))  # a manual night: never asked
    first = _sleep(db, baby, at(D, 7, 30), at(D, 10, 30), EndReason.AUTO_LIMIT)
    second = _sleep(db, baby, at(D, 11), at(D, 14), EndReason.AUTO_LIMIT)
    p = PromptService(db, baby).current(now)
    assert p is not None and p.kind == PromptKind.REVIEW_AUTO_STOP
    assert p.gap_key == str(first.id) and p.sleep is not None and p.sleep.id == first.id
    assert p.night is False
    # Not the newest sleep: "Still asleep" can't reopen it.
    assert p.can_still_asleep is False
    first.reviewed_at = now
    p = PromptService(db, baby).current(now)
    assert p is not None and p.gap_key == str(second.id) and p.can_still_asleep is True
    second.end_reason = EndReason.MANUAL  # its end was fixed in the log: nothing to ask
    assert _kind(db, baby, now) is None


def test_review_skips_stops_older_than_the_lookback(db: Session) -> None:
    baby = _baby(db)
    end = at(D, 13)
    _sleep(db, baby, at(D, 10), end, EndReason.AUTO_LIMIT)
    lookback = timedelta(days=REVIEW_AUTO_STOP_LOOKBACK_DAYS)
    assert _kind(db, baby, end + lookback) == PromptKind.REVIEW_AUTO_STOP
    assert _kind(db, baby, end + lookback + M) is None


def test_review_names_a_night(db: Session) -> None:
    baby = _baby(db)
    _sleep(db, baby, at(D, 19, 30), at(D + timedelta(days=1), 8, 30), EndReason.AUTO_LIMIT)
    p = PromptService(db, baby).review(at(D + timedelta(days=1), 9))
    assert p is not None and p.night is True and p.can_still_asleep is True


def test_review_names_the_day_of_a_stop_on_an_earlier_day(db: Session) -> None:
    """#196: beside a sleep running now, "at 13:00" reads as today; a stop two days ago
    comes with its day (and so does the sleep's start, for the "before the start" error)."""
    baby = _baby(db)
    _sleep(db, baby, at(D, 10), at(D, 13), EndReason.AUTO_LIMIT)
    _sleep(db, baby, at(D + timedelta(days=2), 8), None)  # asleep now
    p = PromptService(db, baby).review(at(D + timedelta(days=2), 8, 40))
    assert p is not None and (p.stopped_on, p.started_on) == (D, D)


def test_review_names_no_day_for_a_stop_today(db: Session) -> None:
    baby = _baby(db)
    _sleep(db, baby, at(D, 10), at(D, 13), EndReason.AUTO_LIMIT)
    p = PromptService(db, baby).review(at(D, 16))
    assert p is not None and (p.stopped_on, p.started_on) == (None, None)


def test_review_day_follows_the_sleep_day_after_midnight(db: Session) -> None:
    """At 02:00 it is still the sleep day of the afternoon before (07:00 cut,
    SLEEP_METRICS §1): "at 13:00" can only be that afternoon, so no day."""
    baby = _baby(db)
    _sleep(db, baby, at(D, 10), at(D, 13), EndReason.AUTO_LIMIT)
    p = PromptService(db, baby).review(at(D + timedelta(days=1), 2))
    assert p is not None and (p.stopped_on, p.started_on) == (None, None)


@pytest.mark.parametrize(
    ("stop_h", "stop_m", "named"),
    [(7, 10, False), (7, 0, False), (6, 59, True), (6, 50, True)],
)
def test_review_day_at_the_seven_oclock_cut(
    db: Session, stop_h: int, stop_m: int, named: bool
) -> None:
    """Review of #211, right at the 07:00 cut (``sleep_day_of``: 07:00 itself starts the
    day). Asked at 06:30 on D+1, still sleep day D: a stop at 07:00 or later on D is in the
    current sleep day (no day), one before 07:00 on D belongs to sleep day D-1 (named)."""
    baby = _baby(db)
    end = at(D, stop_h, stop_m)
    _sleep(db, baby, end - 3 * H, end, EndReason.AUTO_LIMIT)
    p = PromptService(db, baby).review(at(D + timedelta(days=1), 6, 30))
    assert p is not None and p.stopped_on == (D if named else None)


def test_review_of_last_night_names_only_the_evening_start(db: Session) -> None:
    """A night stopped at 06:30 this morning, asked at 08:00: the stop is today's date (no
    day), its 19:00 start was on yesterday's date and sleep day (named)."""
    baby = _baby(db)
    _sleep(db, baby, at(D, 19), at(D + timedelta(days=1), 6, 30), EndReason.AUTO_LIMIT)
    p = PromptService(db, baby).review(at(D + timedelta(days=1), 8))
    assert p is not None and (p.stopped_on, p.started_on) == (None, D)


def test_review_day_is_the_babys_local_date(db: Session) -> None:
    """A stop at 01:30 local time is on the previous UTC date; the day named is local."""
    baby = _baby(db)
    start, end = at(D, 22, 30), at(D + timedelta(days=1), 1, 30)
    assert end.date() == D  # 23:30 UTC the day before
    _sleep(db, baby, start, end, EndReason.AUTO_LIMIT)
    p = PromptService(db, baby).review(at(D + timedelta(days=3), 12))
    assert p is not None and (p.stopped_on, p.started_on) == (D + timedelta(days=1), D)


# The morning after night D: D+1.
MORNING = D + timedelta(days=1)


def _day_before(db: Session, baby: Baby) -> None:
    """The night before D (a family that logs nights), then day D's naps."""
    _sleep(db, baby, at(D - timedelta(days=1), 19, 30), at(D, 6, 30))
    _sleep(db, baby, at(D, 9), at(D, 10))
    _sleep(db, baby, at(D, 13), at(D, 14, 30))


def test_missing_night_in_the_morning(db: Session) -> None:
    baby = _baby(db)
    _day_before(db, baby)
    p = PromptService(db, baby).current(at(MORNING, 8))
    assert p is not None and p.kind == PromptKind.MISSING_NIGHT
    assert p.night_date == D and p.gap_key == D.isoformat()
    # Prefill: the night window, cut at the clock (whole minutes).
    assert (p.suggested_start, p.suggested_end) == (at(D, 19), at(MORNING, 7))


@pytest.mark.parametrize(
    ("clock", "asked"),
    [((6, 59), False), ((7, 0), True), ((11, 59), True), ((12, 0), False), ((20, 0), False)],
)
def test_missing_night_only_in_the_morning(
    db: Session, clock: tuple[int, int], asked: bool
) -> None:
    baby = _baby(db)
    _day_before(db, baby)
    # 06:59 is still sleep day D (its night isn't over); the question needs 07:00-12:00.
    # The forgotten night still shows as long time awake then: that question is tested apart.
    p = PromptService(db, baby).missing_night(at(MORNING, *clock))
    assert (p is not None) == asked


def test_a_logged_night_is_not_missing(db: Session) -> None:
    baby = _baby(db)
    _day_before(db, baby)
    _sleep(db, baby, at(D, 19, 30), at(D, 23, 50))
    _sleep(db, baby, at(D, 23, 55), at(MORNING, 6, 10))
    assert PromptService(db, baby).missing_night(at(MORNING, 8)) is None


def test_a_night_still_running_is_not_missing(db: Session) -> None:
    baby = _baby(db)
    _day_before(db, baby)
    _sleep(db, baby, at(D, 19, 30), None)
    assert PromptService(db, baby).missing_night(at(MORNING, 7, 30)) is None


def test_a_night_that_starts_after_four_is_missing(db: Session) -> None:
    """Rule 4a: with nothing before it, a 05:10 sleep is the night's start, a very late
    bedtime: most likely the night itself was never logged (Yotam, 6 Dec)."""
    baby = _baby(db)
    _day_before(db, baby)
    late = _sleep(db, baby, at(MORNING, 5, 10), at(MORNING, 6, 40))
    p = PromptService(db, baby).missing_night(at(MORNING, 8))
    assert p is not None
    # The prefill ends where the logged sleep starts.
    assert (p.suggested_start, p.suggested_end) == (at(D, 19), at(MORNING, 5, 10))
    # From 03:59 it counts as a logged night.
    late.start_at = at(MORNING, 3, 59)
    db.flush()
    assert PromptService(db, baby).missing_night(at(MORNING, 8)) is None


def test_a_catnap_is_not_a_logged_night(db: Session) -> None:
    """Rule 3: a 17:30-18:00 catnap with no bedtime after it is day D's last nap, so the
    night is still missing (review of PR #179)."""
    baby = _baby(db)
    _day_before(db, baby)
    _sleep(db, baby, at(D, 17, 30), at(D, 18))
    p = PromptService(db, baby).missing_night(at(MORNING, 8))
    assert p is not None and p.suggested_start == at(D, 19)


@pytest.mark.parametrize(
    ("nights_ago", "asked"),
    [
        (None, False),
        (1, True),
        (MISSING_NIGHT_RECENT_NIGHTS_DAYS, True),
        (MISSING_NIGHT_RECENT_NIGHTS_DAYS + 1, False),
    ],
)
def test_missing_night_only_for_a_family_that_logs_nights(
    db: Session, nights_ago: int | None, asked: bool
) -> None:
    """Naps only, or no night logged in the last few sleep days: not asked every morning."""
    baby = _baby(db)
    for k in range(MISSING_NIGHT_RECENT_NIGHTS_DAYS + 2):  # naps every day
        _sleep(db, baby, at(D - timedelta(days=k), 13), at(D - timedelta(days=k), 14))
    if nights_ago is not None:
        night = D - timedelta(days=nights_ago)
        _sleep(db, baby, at(night, 19, 30), at(night + timedelta(days=1), 6, 30))
    assert (PromptService(db, baby).missing_night(at(MORNING, 8)) is not None) == asked


def test_a_new_log_is_not_asked_about_last_night(db: Session) -> None:
    baby = _baby(db)
    _sleep(db, baby, at(MORNING, 7, 30), at(MORNING, 7, 45))  # first sleep ever, this morning
    assert PromptService(db, baby).missing_night(at(MORNING, 8)) is None


def test_forgot_sleep_after_the_age_limit(db: Session) -> None:
    baby = _baby(db, months=9)  # limit 5.5 h
    woke = at(D, 9)
    nap = _sleep(db, baby, at(D, 7, 30), woke)
    service = PromptService(db, baby)
    assert service.forgot_sleep(woke + 5.5 * H) is None
    p = service.forgot_sleep(woke + 5.5 * H + M)
    assert p is not None and p.kind == PromptKind.FORGOT_SLEEP
    assert p.gap_key == str(nap.id) and p.awake_since == woke
    # Prefill: half the limit after the wake-up, until now.
    assert (p.suggested_start, p.suggested_end) == (woke + 2.75 * H, woke + 5.5 * H + M)
    # More than a day awake: nobody logged, not a forgotten tap.
    assert service.forgot_sleep(woke + 24 * H + M) is None


def test_forgot_sleep_uses_the_longest_limit_without_a_birth_date(db: Session) -> None:
    baby = _baby(db, months=None)
    woke = at(D, 9)
    _sleep(db, baby, at(D, 7, 30), woke)
    assert PromptService(db, baby).forgot_sleep(woke + 7.5 * H) is None
    assert PromptService(db, baby).forgot_sleep(woke + 7.5 * H + M) is not None


def test_no_forgot_sleep_while_asleep_or_with_nothing_logged(db: Session) -> None:
    baby = _baby(db)
    assert PromptService(db, baby).forgot_sleep(at(D, 20)) is None
    _sleep(db, baby, at(D, 7), at(D, 8))
    _sleep(db, baby, at(D, 9), None)
    assert PromptService(db, baby).forgot_sleep(at(D, 20)) is None


def test_one_question_at_a_time_in_order(db: Session) -> None:
    baby = _baby(db, months=9)
    _day_before(db, baby)  # last wake-up D 14:30: by 08:00 next day, awake 17.5 h
    now = at(MORNING, 8)
    service = PromptService(db, baby)
    assert service.forgot_sleep(now) is not None
    assert _kind(db, baby, now) == PromptKind.MISSING_NIGHT
    _sleep(db, baby, at(MORNING, 7, 10), at(MORNING, 7, 40), EndReason.AUTO_LIMIT)
    assert _kind(db, baby, now) == PromptKind.REVIEW_AUTO_STOP


# ---------- the automatic stop after "Still asleep" ----------


def test_still_asleep_counts_the_automatic_stop_from_the_answer(db: Session) -> None:
    baby = _baby(db, months=9)  # nap limit 3 h
    start = at(D, 10)
    nap = _sleep(db, baby, start, None)
    assert auto_stop_at(db, baby, nap) == start + 3 * H
    answered = start + 4 * H
    nap.reviewed_at = answered
    assert auto_stop_at(db, baby, nap) == answered + STILL_ASLEEP_EXTRA_MIN * M
    # Never earlier than the usual limit.
    nap.reviewed_at = start
    assert auto_stop_at(db, baby, nap) == start + 3 * H
    # Stopped again: at the new time, and the stop is asked about again.
    nap.reviewed_at = answered
    db.commit()
    stopped = close_overdue(db, baby, now=answered + 3 * H)
    assert stopped is not None
    assert stopped.end_at == answered + STILL_ASLEEP_EXTRA_MIN * M
    assert stopped.end_reason == EndReason.AUTO_LIMIT and stopped.reviewed_at is None


@pytest.mark.parametrize(
    ("late_min", "offered"), [(STILL_ASLEEP_WINDOW_MIN, True), (STILL_ASLEEP_WINDOW_MIN + 1, False)]
)
def test_still_asleep_is_offered_only_soon_after_the_stop(
    db: Session, late_min: int, offered: bool
) -> None:
    baby = _baby(db)
    _sleep(db, baby, at(D, 10), at(D, 13), EndReason.AUTO_LIMIT)
    p = PromptService(db, baby).review(at(D, 13) + late_min * M)
    assert p is not None and p.can_still_asleep is offered


@pytest.mark.parametrize(
    ("case", "offered"),
    [
        ("alone", True),  # the newest sleep, asked soon after its stop
        ("another_open", False),  # another sleep is running: only one may be open
        ("later_sleep", False),  # a later sleep: reopening would overlap it
        ("too_late", False),  # past STILL_ASLEEP_WINDOW_MIN after the stop
        ("long_past_usual_limit", True),  # a night stopped at its cap, asked soon after
    ],
)
def test_can_still_asleep_cases(db: Session, case: str, offered: bool) -> None:
    """Pins when "Was this right?" offers "Still asleep" (release tidy-up after #230).

    Each case on its own: a running sleep that starts *before* the stopped one, so it isn't
    also "a later sleep"; and a night whose usual limit passed hours ago, which the answer
    still accepts because the automatic stop then counts from the answer
    (``STILL_ASLEEP_EXTRA_MIN``), so the prompt must offer it too.
    """
    baby = _baby(db)
    if case == "long_past_usual_limit":
        _sleep(db, baby, at(D, 19, 30), at(D + timedelta(days=1), 8, 30), EndReason.AUTO_LIMIT)
        now = at(D + timedelta(days=1), 8, 30) + STILL_ASLEEP_WINDOW_MIN * M
    else:
        _sleep(db, baby, at(D, 10), at(D, 13), EndReason.AUTO_LIMIT)
        now = at(D, 13, 30)
    if case == "another_open":
        _sleep(db, baby, at(D, 9), None)  # odd data, built so only the open check applies
    elif case == "later_sleep":
        _sleep(db, baby, at(D, 13, 10), at(D, 13, 20))
    elif case == "too_late":
        now = at(D, 13) + (STILL_ASLEEP_WINDOW_MIN + 1) * M
    p = PromptService(db, baby).review(now)
    assert p is not None and p.kind == PromptKind.REVIEW_AUTO_STOP
    assert p.can_still_asleep is offered


# ---------- the API ----------


def _base(world: World) -> str:
    return f"/api/babies/{world.baby_id}/sleep"


def _set_birth(factory: sessionmaker[Session], world: World, months: int) -> None:
    with factory() as s:
        baby = s.get(Baby, uuid.UUID(world.baby_id))
        assert baby is not None
        baby.birth_date = born_months_before(D, months)
        s.commit()


def _add(client: TestClient, world: World, start: datetime, end: datetime) -> str:
    r = client.post(
        _base(world),
        json={"start_at": start.isoformat(), "end_at": end.isoformat()},
        headers=world.mom,
    )
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def _prompt(client: TestClient, world: World, who: dict[str, str]) -> dict[str, object] | None:
    r = client.get(f"{_base(world)}/prompt", headers=who)
    assert r.status_code == 200, r.text
    prompt: dict[str, object] | None = r.json()["prompt"]
    return prompt


def _review(client: TestClient, world: World, who: dict[str, str]) -> dict[str, object] | None:
    """The "Was this right?" question, if that is what the app asks now (these tests are
    about the review only)."""
    p = _prompt(client, world, who)
    return p if p is not None and p["kind"] == "review_auto_stop" else None


Clock = Callable[[datetime], None]


@pytest.fixture
def clock(client: TestClient) -> Iterator[Clock]:
    """Pins the clock of the prompt endpoints (``get_now``: the question, the automatic stop
    it does first, and the answer's time) to a given moment."""

    def pin(now: datetime) -> None:
        client.app.dependency_overrides[get_now] = lambda: now  # type: ignore[attr-defined]

    yield pin
    client.app.dependency_overrides.pop(get_now, None)  # type: ignore[attr-defined]


# The nap below is stopped at 13:00 on day D; the app is opened half an hour later.
STOPPED_AT = at(D, 13)


@pytest.fixture
def stopped_nap(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session], clock: Clock
) -> str:
    """A 9-month-old's nap started at 10:00 on day D and forgotten (limit 3 h), not yet
    stopped; the prompt clock is pinned to 13:30 that day. A fixed day, so it is a nap
    whatever the real time of day (see #170)."""
    clock(STOPPED_AT + 30 * M)
    _set_birth(db_session_factory, world, 9)
    _add(client, world, at(D - timedelta(days=1), 19), at(D, 6, 30))  # the night before
    r = client.post(f"{_base(world)}/start", json={"at": at(D, 10).isoformat()}, headers=world.mom)
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def test_wake_up_at_the_automatic_stop_time_is_asked_about_too(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session], stopped_nap: str
) -> None:
    """The late WAKE UP popup's "At the automatic stop time" (#157) ends the sleep at the
    app's guess, so it gets "Was this right?" like a stop by the app (Yotam on PR #179). The
    popup says so explicitly with ``at_limit`` (#189)."""
    body = {"at": STOPPED_AT.isoformat(), "at_limit": True}
    r = client.post(f"{_base(world)}/stop", json=body, headers=world.dad)
    assert r.status_code == 200 and r.json()["end_reason"] == "auto_limit", r.text
    p = _review(client, world, world.mom)
    assert p is not None and p["gap_key"] == stopped_nap and p["can_still_asleep"] is True
    assert _answer(client, world, stopped_nap, "right", world.mom) == 204
    assert _prompt(client, world, world.dad) is None
    assert _row(db_session_factory, stopped_nap).end_reason == EndReason.AUTO_LIMIT
    assert_stats_match_recompute(db_session_factory, world.baby_id)


def test_opening_the_app_stops_the_sleep_and_asks_about_it(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session], stopped_nap: str
) -> None:
    p = _review(client, world, world.mom)
    assert p is not None and p["kind"] == "review_auto_stop" and p["gap_key"] == stopped_nap
    assert p["can_still_asleep"] is True and p["night"] is False
    assert p["sleep"]["end_reason"] == "auto_limit"  # type: ignore[index]
    assert _row(db_session_factory, stopped_nap).end_reason == EndReason.AUTO_LIMIT


def test_a_consultant_gets_no_question_and_changes_nothing(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session], stopped_nap: str
) -> None:
    assert _prompt(client, world, world.consultant) is None
    row = _row(db_session_factory, stopped_nap)
    assert row.end_at is None and row.reviewed_at is None  # a consultant's read stops nothing
    body = {"sleep_id": stopped_nap, "answer": "right"}
    assert (
        client.post(
            f"{_base(world)}/prompt/review", json=body, headers=world.consultant
        ).status_code
        == 403
    )
    gap = {"gap_key": "x", "answer": "no"}
    for path in ("missing-night", "forgot-sleep"):
        r = client.post(f"{_base(world)}/prompt/{path}", json=gap, headers=world.consultant)
        assert r.status_code == 403
    # An outsider can't even tell the baby exists.
    assert client.get(f"{_base(world)}/prompt", headers=world.stranger).status_code == 404
    r = client.post(f"{_base(world)}/prompt/review", json=body, headers=world.stranger)
    assert r.status_code == 404
    for path in ("missing-night", "forgot-sleep"):
        r = client.post(f"{_base(world)}/prompt/{path}", json=gap, headers=world.stranger)
        assert r.status_code == 404
    assert _row(db_session_factory, stopped_nap).end_at is None


def test_thats_right_resolves_it_for_both_parents(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session], stopped_nap: str
) -> None:
    _review(client, world, world.mom)
    end = _row(db_session_factory, stopped_nap).end_at
    assert end is not None  # the nap was stopped automatically
    body = {"sleep_id": stopped_nap, "answer": "right"}
    r = client.post(f"{_base(world)}/prompt/review", json=body, headers=world.dad)
    assert r.status_code == 204, r.text
    row = _row(db_session_factory, stopped_nap)
    assert row.reviewed_at is not None
    assert (row.end_at, row.end_reason) == (end, EndReason.AUTO_LIMIT)
    assert _review(client, world, world.mom) is None and _review(client, world, world.dad) is None
    # The other parent's late answer: already answered, nothing changes.
    late = {"sleep_id": stopped_nap, "answer": "woke_at", "woke_at": (end - H).isoformat()}
    r = client.post(f"{_base(world)}/prompt/review", json=late, headers=world.mom)
    assert r.status_code == 409 and r.json()["detail"] == "This question has already been answered"
    assert _row(db_session_factory, stopped_nap).end_at == end


def test_woke_at_edits_the_end_and_the_stats(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session], stopped_nap: str
) -> None:
    _review(client, world, world.mom)
    row = _row(db_session_factory, stopped_nap)
    woke = (row.start_at + 80 * M).isoformat()
    r = client.post(
        f"{_base(world)}/prompt/review",
        json={"sleep_id": stopped_nap, "answer": "woke_at", "woke_at": woke},
        headers=world.mom,
    )
    assert r.status_code == 204, r.text
    row = _row(db_session_factory, stopped_nap)
    assert row.end_at == row.start_at + 80 * M and row.end_reason == EndReason.MANUAL
    assert row.reviewed_at is not None
    assert _review(client, world, world.dad) is None
    assert_stats_match_recompute(db_session_factory, world.baby_id)


def test_woke_at_with_the_usual_checks(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session], stopped_nap: str
) -> None:
    """A wake-up before the start, or in the future, is refused and nothing is saved, not
    even the answer. The refusal carries its code, like the sleep endpoints' (#112)."""
    _review(client, world, world.mom)
    row = _row(db_session_factory, stopped_nap)
    refusals = (
        (row.start_at - M, {"detail": WAKE_BEFORE_START, "code": "end_before_start"}),
        (datetime.now(UTC) + H, {"detail": END_IN_FUTURE, "code": "end_in_future"}),
    )
    for woke, body in refusals:
        r = client.post(
            f"{_base(world)}/prompt/review",
            json={"sleep_id": stopped_nap, "answer": "woke_at", "woke_at": woke.isoformat()},
            headers=world.mom,
        )
        assert r.status_code == 409, r.text
        assert r.json() == body
    after = _row(db_session_factory, stopped_nap)
    assert (after.end_at, after.reviewed_at) == (row.end_at, None)


@pytest.mark.parametrize(
    "body",
    [
        {"answer": "woke_at"},  # no time
        {"answer": "right", "woke_at": "2026-12-01T10:00:00+02:00"},  # a time it ignores
        {"answer": "maybe"},
        {"answer": "woke_at", "woke_at": "2026-12-01T10:00:00"},  # no offset
        {"answer": "right", "extra": 1},
    ],
)
def test_review_answers_are_validated(
    client: TestClient, world: World, stopped_nap: str, body: dict[str, object]
) -> None:
    r = client.post(
        f"{_base(world)}/prompt/review", json={"sleep_id": stopped_nap, **body}, headers=world.mom
    )
    assert r.status_code == 422


def test_review_of_another_babys_sleep_is_not_found(
    client: TestClient, world: World, stopped_nap: str
) -> None:
    r = client.post(
        f"{_base(world)}/prompt/review",
        json={"sleep_id": str(uuid.uuid4()), "answer": "right"},
        headers=world.mom,
    )
    assert r.status_code == 404


def _answer(client: TestClient, world: World, sid: str, answer: str, who: dict[str, str]) -> int:
    r = client.post(
        f"{_base(world)}/prompt/review", json={"sleep_id": sid, "answer": answer}, headers=who
    )
    status: int = r.status_code
    return status


def test_still_asleep_reopens_and_stops_again_later(
    client: TestClient,
    world: World,
    db_session_factory: sessionmaker[Session],
    stopped_nap: str,
    clock: Clock,
) -> None:
    _review(client, world, world.mom)  # stopped at 13:00, asked at 13:30
    base = _base(world)
    # The plain reopen still refuses it (#157)...
    assert client.post(f"{base}/{stopped_nap}/reopen", headers=world.mom).status_code == 409
    # ...but "Still asleep" reopens it, with the stop counted from the answer.
    answered = STOPPED_AT + 30 * M
    assert _answer(client, world, stopped_nap, "still_asleep", world.dad) == 204
    row = _row(db_session_factory, stopped_nap)
    assert (row.end_at, row.end_reason, row.reviewed_at) == (None, None, answered)
    stop_at = answered + STILL_ASLEEP_EXTRA_MIN * M
    with db_session_factory() as db:
        baby = db.get(Baby, uuid.UUID(world.baby_id))
        assert baby is not None
        assert auto_stop_at(db, baby, row) == stop_at
        assert close_overdue(db, baby, now=stop_at - M) is None  # not yet
    assert _review(client, world, world.mom) is None
    assert_stats_match_recompute(db_session_factory, world.baby_id)
    # Forgotten again: stopped at the new time (by the next open) and asked about again.
    clock(stop_at + 10 * M)
    p = _review(client, world, world.mom)
    assert p is not None and p["gap_key"] == stopped_nap and p["can_still_asleep"] is True
    assert _row(db_session_factory, stopped_nap).end_at == stop_at
    # Still asleep again, then WAKE UP: an ordinary WAKE UP, and the answer time is cleared.
    assert _answer(client, world, stopped_nap, "still_asleep", world.mom) == 204
    r = client.post(f"{base}/stop", headers=world.mom)
    assert r.status_code == 200 and r.json()["end_reason"] == "button"
    assert _row(db_session_factory, stopped_nap).reviewed_at is None


def test_still_asleep_then_an_end_typed_in_the_log_clears_the_answer_time(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session], stopped_nap: str
) -> None:
    """Review of #179: after "Still asleep", ending the sleep by editing it in the log (not
    WAKE UP) clears ``reviewed_at`` too, as ``update_session`` does when it ends an open
    sleep. The end typed in is the parent's, so nothing is asked about it."""
    _review(client, world, world.mom)  # stopped at 13:00, asked at 13:30
    assert _answer(client, world, stopped_nap, "still_asleep", world.mom) == 204
    assert _row(db_session_factory, stopped_nap).reviewed_at is not None
    woke = STOPPED_AT + 45 * M
    r = client.patch(
        f"{_base(world)}/{stopped_nap}", json={"end_at": woke.isoformat()}, headers=world.dad
    )
    assert r.status_code == 200, r.text
    row = _row(db_session_factory, stopped_nap)
    assert (row.end_at, row.end_reason, row.reviewed_at) == (woke, EndReason.MANUAL, None)
    assert _review(client, world, world.mom) is None
    assert_stats_match_recompute(db_session_factory, world.baby_id)


def test_a_typed_wake_up_at_the_stop_time_is_not_asked_about(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session], stopped_nap: str
) -> None:
    """QA on PR #179: a wake-up time typed in "Woke up earlier…" that happens to equal the
    automatic stop time is a time the parent chose, so no "Was this right?" (#189)."""
    r = client.post(f"{_base(world)}/stop", json={"at": STOPPED_AT.isoformat()}, headers=world.dad)
    assert r.status_code == 200 and r.json()["end_reason"] == "button", r.text
    assert _review(client, world, world.mom) is None
    assert _row(db_session_factory, stopped_nap).end_reason == EndReason.BUTTON


def test_still_asleep_then_wake_up_at_the_new_stop_time_asks_again(
    client: TestClient,
    world: World,
    db_session_factory: sessionmaker[Session],
    stopped_nap: str,
) -> None:
    """Review of PR #179 (#189): a sleep reopened with "Still asleep" has its automatic stop
    counted from the answer. A late WAKE UP whose popup picks that time is the app's guess
    again: ``auto_limit``, and "Was this right?" asks about the new end. (Matching it against
    the old, already-passed stop would save ``button`` with no question.)"""
    _review(client, world, world.mom)  # stopped at 13:00, asked at 13:30
    answered = STOPPED_AT + 30 * M
    assert _answer(client, world, stopped_nap, "still_asleep", world.mom) == 204
    new_stop = answered + STILL_ASLEEP_EXTRA_MIN * M
    body = {"at": new_stop.isoformat(), "at_limit": True}
    r = client.post(f"{_base(world)}/stop", json=body, headers=world.dad)
    assert r.status_code == 200, r.text
    assert r.json()["end_reason"] == "auto_limit"
    row = _row(db_session_factory, stopped_nap)
    assert (row.end_at, row.reviewed_at) == (new_stop, None)
    p = _review(client, world, world.mom)
    assert p is not None and p["gap_key"] == stopped_nap
    assert_stats_match_recompute(db_session_factory, world.baby_id)


@pytest.mark.parametrize(("late", "allowed"), [(0, True), (1, False)])
def test_still_asleep_only_soon_after_the_stop(
    client: TestClient,
    world: World,
    db_session_factory: sessionmaker[Session],
    stopped_nap: str,
    clock: Clock,
    late: int,
    allowed: bool,
) -> None:
    """Answered later than STILL_ASLEEP_WINDOW_MIN after the stop, "Still asleep" would make
    one sleep of hours or days: the app hides it and the server refuses it (review of #179).
    That's right and a wake-up time still work."""
    _review(client, world, world.mom)  # stops it at 13:00
    clock(STOPPED_AT + (STILL_ASLEEP_WINDOW_MIN + late) * M)
    p = _review(client, world, world.mom)
    assert p is not None and p["can_still_asleep"] is allowed
    r = client.post(
        f"{_base(world)}/prompt/review",
        json={"sleep_id": stopped_nap, "answer": "still_asleep"},
        headers=world.mom,
    )
    assert r.status_code == (204 if allowed else 409)
    row = _row(db_session_factory, stopped_nap)
    if not allowed:
        assert r.json()["detail"].startswith("Too long since the automatic stop")
        assert (row.end_at, row.reviewed_at) == (STOPPED_AT, None)
        assert _answer(client, world, stopped_nap, "right", world.mom) == 204


def _review_body(sid: str, answer: str) -> dict[str, str]:
    """A "Was this right?" answer; "woke_at" names a time an hour after the 10:00 start."""
    body = {"sleep_id": sid, "answer": answer}
    if answer == "woke_at":
        body["woke_at"] = at(D, 11).isoformat()
    return body


@pytest.mark.parametrize("answer", ["right", "woke_at", "still_asleep"])
def test_an_answer_about_a_stop_older_than_the_lookback_is_refused(
    client: TestClient,
    world: World,
    db_session_factory: sessionmaker[Session],
    stopped_nap: str,
    clock: Clock,
    answer: str,
) -> None:
    """#245: a minute past the lookback, every answer gets its own 409 (text and code), not
    "already answered", and nothing is saved. Exactly at the lookback it is still taken
    ("Still asleep" is then refused for its own reason, too long to reopen)."""
    _review(client, world, world.mom)  # stops it at 13:00
    lookback = timedelta(days=REVIEW_AUTO_STOP_LOOKBACK_DAYS)
    clock(STOPPED_AT + lookback + M)
    url = f"{_base(world)}/prompt/review"
    r = client.post(url, json=_review_body(stopped_nap, answer), headers=world.mom)
    assert r.status_code == 409
    assert r.json() == {"detail": REVIEW_TOO_OLD, "code": "review_too_old"}
    row = _row(db_session_factory, stopped_nap)
    assert (row.end_at, row.end_reason, row.reviewed_at) == (STOPPED_AT, EndReason.AUTO_LIMIT, None)
    clock(STOPPED_AT + lookback)
    r = client.post(url, json=_review_body(stopped_nap, answer), headers=world.mom)
    if answer == "still_asleep":
        assert r.status_code == 409 and r.json()["detail"] == TOO_LATE_TO_REOPEN
    else:
        assert r.status_code == 204, r.text


def _answer_first(client: TestClient, world: World, sid: str) -> None:
    """The other parent's "That's right"."""
    assert _answer(client, world, sid, "right", world.dad) == 204


def _edit_end(client: TestClient, world: World, sid: str) -> None:
    """The end edited in the log: the stop is no longer automatic."""
    end = {"end_at": (STOPPED_AT - H).isoformat()}
    assert client.patch(f"{_base(world)}/{sid}", json=end, headers=world.dad).status_code == 200


def _reopen(client: TestClient, world: World, sid: str) -> None:
    """Reopened by the other parent's "Still asleep" (a plain reopen refuses it, #157)."""
    assert _answer(client, world, sid, "still_asleep", world.dad) == 204


@pytest.mark.parametrize("change", [_answer_first, _edit_end, _reopen])
@pytest.mark.parametrize("late", [False, True])
def test_already_answered_wins_over_too_old(
    client: TestClient,
    world: World,
    stopped_nap: str,
    clock: Clock,
    change: Callable[[TestClient, World, str], None],
    late: bool,
) -> None:
    """#245: an answered stop, an edited end and a reopened sleep keep "already answered",
    also past the lookback: that is the true reason, so the phone says "another phone"."""
    _review(client, world, world.mom)  # stops it at 13:00
    change(client, world, stopped_nap)
    if late:
        clock(STOPPED_AT + timedelta(days=REVIEW_AUTO_STOP_LOOKBACK_DAYS) + M)
    r = client.post(
        f"{_base(world)}/prompt/review", json=_review_body(stopped_nap, "right"), headers=world.mom
    )
    assert r.status_code == 409
    assert r.json() == {"detail": ALREADY_ANSWERED}


def test_still_asleep_needs_the_newest_sleep(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session], stopped_nap: str
) -> None:
    _review(client, world, world.mom)
    _add(client, world, at(D, 15), at(D, 16))  # a later sleep
    p = _review(client, world, world.mom)
    assert p is not None and p["can_still_asleep"] is False
    r = client.post(
        f"{_base(world)}/prompt/review",
        json={"sleep_id": stopped_nap, "answer": "still_asleep"},
        headers=world.mom,
    )
    assert r.status_code == 409
    row = _row(db_session_factory, stopped_nap)
    assert row.end_at is not None and row.reviewed_at is None


@pytest.fixture
def awake_long(client: TestClient, world: World, db_session_factory: sessionmaker[Session]) -> str:
    """A 9-month-old (limit 5.5 h) awake for 6 h since a nap. Returns the nap's id."""
    _set_birth(db_session_factory, world, 9)
    now = datetime.now(UTC).replace(microsecond=0)
    return _add(client, world, now - 7 * H, now - 6 * H)


def test_forgot_sleep_add_it(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session], awake_long: str
) -> None:
    p = _prompt(client, world, world.mom)
    assert p is not None and p["kind"] == "forgot_sleep" and p["gap_key"] == awake_long
    now = datetime.now(UTC).replace(microsecond=0)
    sleep = {"start_at": (now - 3 * H).isoformat(), "end_at": (now - 2 * H).isoformat()}
    r = client.post(
        f"{_base(world)}/prompt/forgot-sleep",
        json={"gap_key": awake_long, "answer": "add", "sleep": sleep},
        headers=world.dad,
    )
    assert r.status_code == 204, r.text
    rows = client.get(_base(world), headers=world.mom).json()
    assert len(rows) == 2 and rows[0]["end_reason"] == "manual"
    assert _prompt(client, world, world.mom) is None
    assert_stats_match_recompute(db_session_factory, world.baby_id)


def test_forgot_sleep_no_resolves_it_for_both(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session], awake_long: str
) -> None:
    gap = {"gap_key": awake_long, "answer": "no"}
    r = client.post(f"{_base(world)}/prompt/forgot-sleep", json=gap, headers=world.mom)
    assert r.status_code == 204
    assert _prompt(client, world, world.dad) is None
    r = client.post(f"{_base(world)}/prompt/forgot-sleep", json=gap, headers=world.dad)
    assert r.status_code == 409
    with db_session_factory() as db:
        rows = db.scalars(select(PromptDismissal)).all()
        mom = db.scalar(select(User).where(User.email == "mom@x.com"))
        assert mom is not None
        assert [(d.kind, d.gap_key, d.dismissed_by_id) for d in rows] == [
            (PromptKind.FORGOT_SLEEP, awake_long, mom.id)
        ]


def test_forgot_sleep_answer_to_an_old_gap_is_refused(
    client: TestClient, world: World, awake_long: str
) -> None:
    """The other parent logged a sleep meanwhile: the question no longer applies, and an
    "add" based on it adds nothing."""
    now = datetime.now(UTC).replace(microsecond=0)
    _add(client, world, now - 3 * H, now - 2 * H)
    sleep = {"start_at": (now - 5 * H).isoformat(), "end_at": (now - 4 * H).isoformat()}
    r = client.post(
        f"{_base(world)}/prompt/forgot-sleep",
        json={"gap_key": awake_long, "answer": "add", "sleep": sleep},
        headers=world.mom,
    )
    assert r.status_code == 409
    assert len(client.get(_base(world), headers=world.mom).json()) == 2


@pytest.mark.parametrize(
    "body",
    [
        {"gap_key": "k", "answer": "add"},  # no sleep
        {
            "gap_key": "k",
            "answer": "no",
            "sleep": {"start_at": "2026-12-01T10:00:00Z", "end_at": "2026-12-01T11:00:00Z"},
        },
        {"gap_key": "", "answer": "no"},
        {"gap_key": "k" * 65, "answer": "no"},
        {"gap_key": "k", "answer": "no", "extra": 1},
        {
            "gap_key": "k",
            "answer": "add",
            "sleep": {"start_at": "2026-12-01T11:00:00Z", "end_at": "2026-12-01T10:00:00Z"},
        },
    ],
)
def test_gap_answers_are_validated(
    client: TestClient, world: World, body: dict[str, object]
) -> None:
    for path in ("missing-night", "forgot-sleep"):
        r = client.post(f"{_base(world)}/prompt/{path}", json=body, headers=world.mom)
        assert r.status_code == 422, (path, body)


@pytest.fixture
def morning(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session], clock: Clock
) -> datetime:
    """08:00 the morning after night D: the night before D and day D's naps are logged, night
    D isn't. The clock of the prompt endpoints is pinned to it."""
    _set_birth(db_session_factory, world, 9)
    _add(client, world, at(D - timedelta(days=1), 19, 30), at(D, 6, 30))
    _add(client, world, at(D, 9), at(D, 10))
    _add(client, world, at(D, 13), at(D, 14, 30))
    now = at(MORNING, 8)
    clock(now)
    return now


def test_missing_night_add_it(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session], morning: datetime
) -> None:
    p = _prompt(client, world, world.mom)
    assert p is not None and p["kind"] == "missing_night" and p["night_date"] == D.isoformat()
    sleep = {"start_at": at(D, 19, 15).isoformat(), "end_at": at(MORNING, 6, 20).isoformat()}
    r = client.post(
        f"{_base(world)}/prompt/missing-night",
        json={"gap_key": D.isoformat(), "answer": "add", "sleep": sleep},
        headers=world.dad,
    )
    assert r.status_code == 204, r.text
    rows = client.get(_base(world), headers=world.mom).json()
    night = [r for r in rows if r["night"] and r["sleep_day"] == D.isoformat()]
    assert len(night) == 1
    assert _prompt(client, world, world.mom) is None
    assert_stats_match_recompute(db_session_factory, world.baby_id)


def test_an_add_it_refused_for_an_overlap_keeps_the_question(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session], morning: datetime
) -> None:
    """Review of #179: "Add it" with a night that overlaps a logged nap is refused (409)
    like any added sleep, and saves nothing: neither the sleep nor the "answered" row, so
    the question is still asked."""
    before = client.get(_base(world), headers=world.mom).json()
    sleep = {"start_at": at(D, 14).isoformat(), "end_at": at(MORNING, 6).isoformat()}
    r = client.post(
        f"{_base(world)}/prompt/missing-night",
        json={"gap_key": D.isoformat(), "answer": "add", "sleep": sleep},
        headers=world.mom,
    )
    assert r.status_code == 409, r.text
    # With its code, so the Add sheet shows it in the app's words (#112).
    assert r.json() == {"detail": OVERLAPS, "code": "overlaps_existing"}
    assert client.get(_base(world), headers=world.mom).json() == before
    with db_session_factory() as db:
        assert db.scalars(select(PromptDismissal)).all() == []
    p = _prompt(client, world, world.dad)
    assert p is not None and p["kind"] == "missing_night" and p["night_date"] == D.isoformat()


def _skip_night(client: TestClient, world: World, who: dict[str, str]) -> int:
    r = client.post(
        f"{_base(world)}/prompt/missing-night",
        json={"gap_key": D.isoformat(), "answer": "no"},
        headers=who,
    )
    status: int = r.status_code
    return status


def test_missing_night_skip_also_answers_the_time_awake(
    client: TestClient, world: World, morning: datetime, clock: Clock
) -> None:
    """Skipped, the night isn't asked about again, and neither is the same time awake
    (since 14:30 yesterday, before the night) as a forgotten sleep, later that day too."""
    assert _skip_night(client, world, world.mom) == 204
    assert _prompt(client, world, world.dad) is None
    assert _skip_night(client, world, world.dad) == 409
    clock(at(MORNING, 13))
    assert _prompt(client, world, world.mom) is None


def test_missing_night_skip_keeps_the_question_about_a_later_gap(
    client: TestClient, world: World, morning: datetime, clock: Clock
) -> None:
    """A nap logged this morning, after the night window: skipping the night says nothing
    about the time awake since that nap, which is asked about once it runs long (review of
    PR #179)."""
    nap = _add(client, world, at(MORNING, 7, 15), at(MORNING, 7, 45))
    assert _skip_night(client, world, world.mom) == 204
    clock(at(MORNING, 7, 45) + 5.5 * H + M)  # a 9-month-old's limit, plus a minute
    p = _prompt(client, world, world.mom)
    assert p is not None and p["kind"] == "forgot_sleep" and p["gap_key"] == nap


def test_the_unique_answer_gives_409_when_two_parents_pass_the_check_at_once(
    client: TestClient,
    world: World,
    db_session_factory: sessionmaker[Session],
    morning: datetime,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Both parents' answers pass ``_still_open`` at the same moment: the unique constraint
    decides, the second gets 409, and an "Add it" doesn't add the sleep twice (QA and review
    of PR #179, #155)."""
    monkeypatch.setattr(PromptService, "_still_open", lambda self, kind, key, now: True)
    assert _skip_night(client, world, world.mom) == 204
    assert _skip_night(client, world, world.dad) == 409
    gap = {"gap_key": "forgot-gap", "answer": "add"}
    sleep = {"start_at": at(MORNING, 6, 0).isoformat(), "end_at": at(MORNING, 6, 30).isoformat()}
    path = f"{_base(world)}/prompt/forgot-sleep"
    r = client.post(path, json={**gap, "sleep": sleep}, headers=world.mom)
    assert r.status_code == 204, r.text
    later = {"start_at": at(MORNING, 7, 0).isoformat(), "end_at": at(MORNING, 7, 30).isoformat()}
    r = client.post(path, json={**gap, "sleep": later}, headers=world.dad)
    assert r.status_code == 409 and r.json()["detail"] == "This question has already been answered"
    with db_session_factory() as db:
        keys = sorted((d.kind, d.gap_key) for d in db.scalars(select(PromptDismissal)))
        added = db.scalars(
            select(SleepSession).where(SleepSession.start_at >= at(MORNING, 0))
        ).all()
    # One row per question: the night (skipped once) and "forgot-gap" (added once); the
    # third row is the time awake before the night, which the skip also answered.
    assert [k for k in keys if k[1] in ("forgot-gap", D.isoformat())] == [
        (PromptKind.FORGOT_SLEEP, "forgot-gap"),
        (PromptKind.MISSING_NIGHT, D.isoformat()),
    ]
    assert len(keys) == 3
    assert [s.start_at for s in added] == [at(MORNING, 6)]


@pytest.mark.skipif(
    not os.environ.get("TEST_DATABASE_URL"), reason="a real concurrent race needs Postgres"
)
def test_two_parents_add_it_at_the_same_moment_on_postgres(
    world: World,
    db_session_factory: sessionmaker[Session],
    morning: datetime,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two "Add it" at once, both past the check, in two transactions: the first commits the
    sleep, the second waits on the unique row, then gets 409 (no duplicate, no 500)."""
    both_checked = threading.Barrier(2, timeout=10)
    real = PromptService._still_open

    def still_open_then_wait(
        self: PromptService, kind: PromptKind, key: str, now: datetime
    ) -> bool:
        ok = real(self, kind, key, now)
        both_checked.wait()
        return ok

    monkeypatch.setattr(PromptService, "_still_open", still_open_then_wait)
    results: list[str] = []
    body = GapAnswer.model_validate(
        {
            "gap_key": D.isoformat(),
            "answer": "add",
            "sleep": {"start_at": at(D, 19, 20).isoformat(), "end_at": at(MORNING, 6).isoformat()},
        }
    )

    def answer(email: str) -> None:
        with db_session_factory() as db:
            baby = db.get(Baby, uuid.UUID(world.baby_id))
            user = db.scalar(select(User).where(User.email == email))
            assert baby is not None and user is not None
            try:
                PromptService(db, baby).answer_gap(PromptKind.MISSING_NIGHT, user, body, morning)
                results.append("ok")
            except SleepError as e:
                results.append(str(e))

    threads = [threading.Thread(target=answer, args=(e,)) for e in ("mom@x.com", "dad@x.com")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert sorted(results) == ["This question has already been answered", "ok"]
    with db_session_factory() as db:
        nights = db.scalars(select(SleepSession).where(SleepSession.start_at == at(D, 19, 20)))
        assert len(nights.all()) == 1
    assert_stats_match_recompute(db_session_factory, world.baby_id)


def test_missing_night_answer_for_another_day_is_refused(
    client: TestClient, world: World, morning: datetime
) -> None:
    for key in ((D - timedelta(days=1)).isoformat(), "not-a-date"):
        r = client.post(
            f"{_base(world)}/prompt/missing-night",
            json={"gap_key": key, "answer": "no"},
            headers=world.mom,
        )
        assert r.status_code == 409


def test_a_consultants_read_never_closes_a_sleep_through_any_prompt_path(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session], stopped_nap: str
) -> None:
    """Belt and braces for Yotam's rule (7 Dec): the prompt read calls close_overdue only
    for a parent."""
    calls: list[str] = []
    real = auto_stop.close_overdue

    def spy(db: Session, baby: Baby, now: datetime | None = None) -> SleepSession | None:
        calls.append("close")
        return real(db, baby, now)

    auto_stop.close_overdue = spy
    try:
        _prompt(client, world, world.consultant)
        assert calls == []
        _prompt(client, world, world.mom)
        assert calls == ["close"]
    finally:
        auto_stop.close_overdue = real
