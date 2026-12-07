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

import uuid
from collections.abc import Iterator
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
from baby_sleep.services import auto_stop
from baby_sleep.services.auto_stop import auto_stop_at, close_overdue
from baby_sleep.services.prompts import PromptService, forgot_sleep_limit
from baby_sleep.tuning import (
    FORGOT_SLEEP_AWAKE_LIMITS,
    FORGOT_SLEEP_NO_AGE,
    REVIEW_AUTO_STOP_LOOKBACK_DAYS,
    STILL_ASLEEP_EXTRA_MIN,
)
from tests.conftest import World, assert_stats_match_recompute

TZ = ZoneInfo("Asia/Jerusalem")
H = timedelta(hours=1)
M = timedelta(minutes=1)
# Days well in the past, so every pinned "now" is before the real clock (the server refuses
# future times by its own clock).
D = datetime.now(TZ).date() - timedelta(days=4)


def at(d: date, hh: int, mm: int = 0) -> datetime:
    """``hh:mm`` on day ``d`` in Israel, as UTC."""
    return datetime.combine(d, time(hh, mm), tzinfo=TZ).astimezone(UTC)


def born_months_before(d: date, months: int) -> datetime:
    """A birth date that makes a baby exactly ``months`` (completed) old on ``d``."""
    y, m = divmod(d.year * 12 + d.month - 1 - months, 12)
    return datetime(y, m + 1, min(d.day, 28), tzinfo=UTC)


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


# The morning after night D: D+1.
MORNING = D + timedelta(days=1)


def _day_before(db: Session, baby: Baby) -> None:
    """Day D's naps: the log existed before last night."""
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
    """The "Was this right?" question, if that is what the app asks now. The fixtures' log
    ends days ago, so in a real morning (07:00-12:00) the endpoint, on the real clock, may
    rightly ask about last night instead: these tests are about the review only."""
    p = _prompt(client, world, who)
    return p if p is not None and p["kind"] == "review_auto_stop" else None


def _row(factory: sessionmaker[Session], sid: str) -> SleepSession:
    with factory() as s:
        row = s.get(SleepSession, uuid.UUID(sid))
        assert row is not None
        return row


@pytest.fixture
def stopped_nap(client: TestClient, world: World, db_session_factory: sessionmaker[Session]) -> str:
    """A 9-month-old's nap started at 10:00 four days ago and forgotten (limit 3 h), not yet
    stopped. A fixed morning, so it is a nap whatever the real time of day (see #170)."""
    _set_birth(db_session_factory, world, 9)
    _add(client, world, at(D - timedelta(days=1), 19), at(D, 6, 30))  # the night before
    r = client.post(f"{_base(world)}/start", json={"at": at(D, 10).isoformat()}, headers=world.mom)
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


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
    assert _row(db_session_factory, stopped_nap).end_at is None


def test_thats_right_resolves_it_for_both_parents(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session], stopped_nap: str
) -> None:
    _review(client, world, world.mom)
    end = _row(db_session_factory, stopped_nap).end_at
    body = {"sleep_id": stopped_nap, "answer": "right"}
    r = client.post(f"{_base(world)}/prompt/review", json=body, headers=world.dad)
    assert r.status_code == 204, r.text
    row = _row(db_session_factory, stopped_nap)
    assert row.reviewed_at is not None
    assert (row.end_at, row.end_reason) == (end, EndReason.AUTO_LIMIT)
    assert _review(client, world, world.mom) is None and _review(client, world, world.dad) is None
    # The other parent's late answer: already answered, nothing changes.
    late = {"sleep_id": stopped_nap, "answer": "woke_at", "woke_at": (end - H).isoformat()}  # type: ignore[operator]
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
    even the answer."""
    _review(client, world, world.mom)
    row = _row(db_session_factory, stopped_nap)
    for woke in (row.start_at - M, datetime.now(UTC) + H):
        r = client.post(
            f"{_base(world)}/prompt/review",
            json={"sleep_id": stopped_nap, "answer": "woke_at", "woke_at": woke.isoformat()},
            headers=world.mom,
        )
        assert r.status_code == 409, r.text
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


def test_still_asleep_reopens_and_stops_again_later(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session], stopped_nap: str
) -> None:
    _review(client, world, world.mom)
    base = _base(world)
    # The plain reopen still refuses it (#157)...
    assert client.post(f"{base}/{stopped_nap}/reopen", headers=world.mom).status_code == 409
    # ...but "Still asleep" reopens it.
    before = datetime.now(UTC)
    r = client.post(
        f"{base}/prompt/review",
        json={"sleep_id": stopped_nap, "answer": "still_asleep"},
        headers=world.dad,
    )
    assert r.status_code == 204, r.text
    status = client.get(f"{base}/status", headers=world.mom).json()  # a read doesn't stop it
    assert status["is_sleeping"] is True and status["current"]["id"] == stopped_nap
    stop_at = datetime.fromisoformat(status["auto_stop_at"])
    extra = STILL_ASLEEP_EXTRA_MIN * M
    assert before + extra <= stop_at <= datetime.now(UTC) + extra
    assert _review(client, world, world.mom) is None
    assert_stats_match_recompute(db_session_factory, world.baby_id)
    # Forgotten again: stopped at the new time and asked about again.
    with db_session_factory() as db:
        baby = db.get(Baby, uuid.UUID(world.baby_id))
        assert baby is not None
        stopped = close_overdue(db, baby, now=stop_at)
        assert stopped is not None and stopped.end_at == stop_at
    p = _review(client, world, world.mom)
    assert p is not None and p["kind"] == "review_auto_stop" and p["gap_key"] == stopped_nap
    # WAKE UP on a reopened sleep is an ordinary WAKE UP.
    r = client.post(
        f"{base}/prompt/review",
        json={"sleep_id": stopped_nap, "answer": "still_asleep"},
        headers=world.mom,
    )
    assert r.status_code == 204
    r = client.post(f"{base}/stop", headers=world.mom)
    assert r.status_code == 200 and r.json()["end_reason"] == "button"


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
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> Iterator[datetime]:
    """08:00 the morning after night D, with day D's naps logged and no night. The clock of
    the prompt endpoints is pinned to it."""
    _set_birth(db_session_factory, world, 9)
    _add(client, world, at(D, 9), at(D, 10))
    _add(client, world, at(D, 13), at(D, 14, 30))
    now = at(MORNING, 8)
    client.app.dependency_overrides[get_now] = lambda: now  # type: ignore[attr-defined]
    yield now
    client.app.dependency_overrides.pop(get_now)  # type: ignore[attr-defined]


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
    night = [r for r in rows if r["night"]]
    assert len(night) == 1 and night[0]["sleep_day"] == D.isoformat()
    assert _prompt(client, world, world.mom) is None
    assert_stats_match_recompute(db_session_factory, world.baby_id)


def test_missing_night_skip_also_answers_the_time_awake(
    client: TestClient, world: World, morning: datetime
) -> None:
    """Skipped, the night isn't asked about again, and neither is the same time awake
    (since 14:30 yesterday) as a forgotten sleep."""
    r = client.post(
        f"{_base(world)}/prompt/missing-night",
        json={"gap_key": D.isoformat(), "answer": "no"},
        headers=world.mom,
    )
    assert r.status_code == 204, r.text
    assert _prompt(client, world, world.dad) is None
    r = client.post(
        f"{_base(world)}/prompt/missing-night",
        json={"gap_key": D.isoformat(), "answer": "no"},
        headers=world.dad,
    )
    assert r.status_code == 409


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

    auto_stop.close_overdue = spy  # type: ignore[assignment]
    try:
        _prompt(client, world, world.consultant)
        assert calls == []
        _prompt(client, world, world.mom)
        assert calls == ["close"]
    finally:
        auto_stop.close_overdue = real  # type: ignore[assignment]
