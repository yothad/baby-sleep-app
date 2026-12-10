"""Data-quality hints (#36): GET /api/babies/{id}/stats/hints?days=7|14|30.

Two kinds of gentle hint, never errors:

* **long awake**: a sleep day whose longest wake window (``sleepstats`` ``wake_windows_min``)
  is implausibly long for the age, by the same check as "Did you forget to log a sleep?"
  (#30, ``prompts.awake_too_long``);
* **auto-stopped**: a sleep the automatic stop (#29) ended at its limit that nobody has
  confirmed yet, so its end is a guess; also an open sleep already past its limit, shown
  as it will be once the stop is saved (``auto_stop.shown_as_auto_stopped``).

The cases are worked out by hand from the logged times below (Israel time, baby 7 months
old, so the awake limit is 5 h 30 m = 330 min, ``tuning.FORGOT_SLEEP_AWAKE_LIMITS``).
"""

import uuid
from collections.abc import Sequence
from collections.abc import Set as AbstractSet
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from baby_sleep.models import Baby, BabyMember, EndReason, SleepSession, SleepSource
from baby_sleep.routers.stats import get_now
from baby_sleep.services.prompts import awake_too_long, forgot_sleep_limit
from baby_sleep.sleepstats.store import recompute_all
from baby_sleep.tuning import FORGOT_SLEEP_MAX_GAP_MIN, FORGOT_SLEEP_NO_AGE
from tests.conftest import World

TZ = ZoneInfo("Asia/Jerusalem")
DAY_X = date(2026, 12, 3)  # "today" (sleep day of the pinned clock)
NOW = datetime.combine(DAY_X, time(12, 0), tzinfo=TZ).astimezone(UTC)
BIRTH = datetime(2026, 4, 15, tzinfo=UTC)  # 7 months old all fortnight: limit 330 min


def _at(d: date, hh: int, mm: int = 0) -> datetime:
    """Local clock time on day ``d`` (Israel), as UTC."""
    return datetime.combine(d, time(hh, mm), tzinfo=TZ).astimezone(UTC)


def _ago(n: int) -> date:
    return DAY_X - timedelta(days=n)


def _get(client: TestClient, world: World, days: Any = 7, who: str = "mom") -> Any:
    return client.get(
        f"/api/babies/{world.baby_id}/stats/hints",
        params={"days": days},
        headers=getattr(world, who),
    )


def _pin(client: TestClient, now: datetime = NOW) -> None:
    client.app.dependency_overrides[get_now] = lambda: now  # type: ignore[attr-defined]


def _sleep(
    baby_id: uuid.UUID,
    start: datetime,
    end: datetime | None,
    reason: EndReason | None = None,
    reviewed_at: datetime | None = None,
) -> SleepSession:
    return SleepSession(
        baby_id=baby_id,
        start_at=start,
        end_at=end,
        source=SleepSource.MANUAL,
        end_reason=reason,
        reviewed_at=reviewed_at,
    )


# Afternoon nap per day (days ago -> (start, end) or None for no afternoon nap). Every day
# also has a 09:00-10:00 nap and the night 19:30-06:00, so the wake windows are
# 06:00->09:00 (180), 10:00->afternoon nap, afternoon nap->19:30.
AFTERNOON: dict[int, tuple[tuple[int, int], tuple[int, int]] | None] = {
    8: None,  # outside the 7-day window: 10:00->19:30 = 570, never listed in it
    5: None,  # 10:00->19:30 = 570 min > 330: a hint
    4: ((13, 0), (13, 59)),  # 13:59->19:30 = 331 min: just over, a hint
    2: ((13, 0), (14, 0)),  # 14:00->19:30 = 330 min: exactly the limit, no hint
}


def _make_baby(
    world: World,
    db_session_factory: sessionmaker[Session],
    *,
    extra: Sequence[tuple[datetime, datetime | None, EndReason | None, datetime | None]] = (),
    skip_afternoon: AbstractSet[int] = frozenset(),
) -> None:
    """Ten nights 19:30-06:00 ending the morning of DAY_X, naps 09:00-10:00 and
    13:00-14:30 (or ``AFTERNOON``'s), plus the ``extra`` sleeps."""
    with db_session_factory() as db:
        baby = db.get(Baby, uuid.UUID(world.baby_id))
        assert baby is not None
        baby.timezone = str(TZ)
        baby.birth_date = BIRTH
        for n in range(10, 0, -1):
            d = _ago(n)
            db.add(_sleep(baby.id, _at(d, 19, 30), _at(d + timedelta(days=1), 6)))
            if n == 10:
                continue  # its morning is before the first night
            db.add(_sleep(baby.id, _at(d, 9), _at(d, 10)))
            if n in skip_afternoon:
                continue
            nap = AFTERNOON.get(n, ((13, 0), (14, 30)))
            if nap is not None:
                (sh, sm), (eh, em) = nap
                db.add(_sleep(baby.id, _at(d, sh, sm), _at(d, eh, em)))
        for start, end, reason, reviewed in extra:
            db.add(_sleep(baby.id, start, end, reason, reviewed))
        db.flush()
        recompute_all(db, baby)
        db.commit()


# ---------- the shared "implausible awake time" check (#30) ----------


def test_awake_too_long_is_strictly_over_the_age_limit():
    # 7 months: 330 min
    assert forgot_sleep_limit(7) == timedelta(minutes=330)
    assert not awake_too_long(timedelta(minutes=330), 7)
    assert awake_too_long(timedelta(minutes=331), 7)
    # 4 months: 270 min
    assert not awake_too_long(timedelta(minutes=270), 4)
    assert awake_too_long(timedelta(minutes=271), 4)


def test_awake_too_long_without_birth_date_uses_the_longest_limit():
    assert not awake_too_long(timedelta(minutes=FORGOT_SLEEP_NO_AGE), None)
    assert awake_too_long(timedelta(minutes=FORGOT_SLEEP_NO_AGE + 1), None)


def test_awake_longer_than_the_max_gap_is_not_a_forgotten_sleep():
    """Over a day awake means nobody logged, not a forgotten SLEEP tap (as the prompt)."""
    assert awake_too_long(timedelta(minutes=FORGOT_SLEEP_MAX_GAP_MIN), 7)
    assert not awake_too_long(timedelta(minutes=FORGOT_SLEEP_MAX_GAP_MIN + 1), 7)


# ---------- long awake days ----------


def test_long_awake_days_by_hand(client, world, db_session_factory):
    _make_baby(world, db_session_factory)
    _pin(client)
    r = _get(client, world, 7)
    assert r.status_code == 200, r.text
    body = r.json()
    # Last completed night: the one of DAY_X-1 (over at 07:00 today), so the 7 days are
    # DAY_X-7 .. DAY_X-1, plus today so far.
    assert body["days"] == 7
    assert body["first"] == _ago(7).isoformat()
    assert body["last"] == DAY_X.isoformat()
    assert body["long_awake"] == [
        {"date": _ago(5).isoformat(), "longest_awake_min": 570, "usual_max_min": 330},
        {"date": _ago(4).isoformat(), "longest_awake_min": 331, "usual_max_min": 330},
    ]
    assert body["auto_stopped"] == []


def test_a_longer_window_reaches_further_back(client, world, db_session_factory):
    _make_baby(world, db_session_factory)
    _pin(client)
    body = _get(client, world, 14).json()
    assert [h["date"] for h in body["long_awake"]] == [
        _ago(8).isoformat(),
        _ago(5).isoformat(),
        _ago(4).isoformat(),
    ]


def test_regular_log_has_no_hints(client, world, db_session_factory):
    with db_session_factory() as db:
        baby = db.get(Baby, uuid.UUID(world.baby_id))
        assert baby is not None
        baby.timezone, baby.birth_date = str(TZ), BIRTH
        for n in range(7, 0, -1):
            d = _ago(n)
            db.add(_sleep(baby.id, _at(d, 9), _at(d, 10)))
            db.add(_sleep(baby.id, _at(d, 13), _at(d, 14, 30)))
            db.add(_sleep(baby.id, _at(d, 19, 30), _at(d + timedelta(days=1), 6)))
        db.flush()
        recompute_all(db, baby)
        db.commit()
    _pin(client)
    body = _get(client, world).json()
    assert body["long_awake"] == [] and body["auto_stopped"] == []


def test_younger_baby_gets_a_lower_limit(client, world, db_session_factory):
    """At 4 months the limit is 270 min: 14:30->19:30 (300) is now too long every day."""
    _make_baby(world, db_session_factory)
    with db_session_factory() as db:
        baby = db.get(Baby, uuid.UUID(world.baby_id))
        assert baby is not None
        baby.birth_date = datetime(2026, 7, 15, tzinfo=UTC)  # 4 months all week
        db.commit()
    _pin(client)
    body = _get(client, world).json()
    assert {h["usual_max_min"] for h in body["long_awake"]} == {270}
    by_day = {h["date"]: h["longest_awake_min"] for h in body["long_awake"]}
    assert by_day[_ago(7).isoformat()] == 300
    assert by_day[_ago(5).isoformat()] == 570
    assert _ago(2).isoformat() in by_day  # 330 > 270


def test_empty_baby_has_no_hints(client, world):
    _pin(client)
    r = _get(client, world)
    assert r.status_code == 200
    body = r.json()
    assert body["long_awake"] == [] and body["auto_stopped"] == []
    # No completed night: the window ends today.
    assert body["last"] == DAY_X.isoformat()
    assert body["first"] == _ago(6).isoformat()


# ---------- automatic stops ----------


def test_unconfirmed_auto_stops_in_the_window(client, world, db_session_factory):
    nap_start = _at(_ago(1), 13)  # replaces DAY_X-1's afternoon nap
    old_start = _at(_ago(9), 15)  # outside the window
    confirmed = _at(_ago(3), 16)  # "That's right" was answered
    _make_baby(
        world,
        db_session_factory,
        skip_afternoon={1},
        extra=[
            (nap_start, nap_start + timedelta(hours=3), EndReason.AUTO_LIMIT, None),
            (old_start, old_start + timedelta(minutes=30), EndReason.AUTO_LIMIT, None),
            (confirmed, confirmed + timedelta(minutes=30), EndReason.AUTO_LIMIT, NOW),
        ],
    )
    _pin(client)
    body = _get(client, world).json()
    assert len(body["auto_stopped"]) == 1
    hint = body["auto_stopped"][0]
    assert hint["date"] == _ago(1).isoformat()
    assert hint["night"] is False
    assert hint["minutes"] == 180
    assert datetime.fromisoformat(hint["start_at"]) == nap_start
    assert datetime.fromisoformat(hint["end_at"]) == nap_start + timedelta(hours=3)
    assert hint["running"] is False


def test_each_stop_is_labelled_with_the_sleeps_around_it(client, world, db_session_factory):
    """Three unconfirmed stops; the middle one is a nap at 05:30 after a night that ended at
    04:00. 90 minutes awake since 04:00 makes it a nap of that day (SLEEP_METRICS §2, rule
    4a), which needs the night before it as context, not only the other stops (review of
    #212: it came back as the night before)."""
    early = _at(_ago(3), 5, 30)
    older, newer = _at(_ago(6), 15, 30), _at(_ago(1), 15, 30)
    _make_baby(
        world,
        db_session_factory,
        extra=[
            (older, older + timedelta(minutes=30), EndReason.AUTO_LIMIT, None),
            (early, early + timedelta(hours=3), EndReason.AUTO_LIMIT, None),
            (newer, newer + timedelta(minutes=30), EndReason.AUTO_LIMIT, None),
        ],
    )
    with db_session_factory() as db:
        baby = db.get(Baby, uuid.UUID(world.baby_id))
        assert baby is not None
        night = db.query(SleepSession).filter(SleepSession.start_at == _at(_ago(4), 19, 30)).one()
        night.end_at = _at(_ago(3), 4)
        db.flush()
        recompute_all(db, baby)
        db.commit()
    _pin(client)
    hints = _get(client, world).json()["auto_stopped"]
    assert [(h["date"], h["night"], h["minutes"]) for h in hints] == [
        (_ago(6).isoformat(), False, 30),
        (_ago(3).isoformat(), False, 180),
        (_ago(1).isoformat(), False, 30),
    ]


def test_auto_stopped_night_is_labelled_night(client, world, db_session_factory):
    """A night stopped at the 09:00 cap: its sleep day is the evening it started."""
    _make_baby(world, db_session_factory)
    with db_session_factory() as db:
        baby = db.get(Baby, uuid.UUID(world.baby_id))
        assert baby is not None
        night = db.query(SleepSession).filter(SleepSession.start_at == _at(_ago(1), 19, 30)).one()
        night.end_at, night.end_reason = _at(DAY_X, 9), EndReason.AUTO_LIMIT
        db.flush()
        recompute_all(db, baby)
        db.commit()
    _pin(client)
    hints = _get(client, world).json()["auto_stopped"]
    assert [(h["date"], h["night"], h["minutes"]) for h in hints] == [
        (_ago(1).isoformat(), True, 13 * 60 + 30)
    ]


@pytest.mark.parametrize("who", ["mom", "consultant"])
def test_open_sleep_past_its_limit_is_shown_stopped_but_not_saved(
    client, world, db_session_factory, who
):
    """A nap open since 08:00 is past the 3 h limit at 12:00: the hint shows it ended at
    11:00, as the parents will see it, but this read changes nothing."""
    start = _at(DAY_X, 8)
    _make_baby(world, db_session_factory, extra=[(start, None, None, None)])
    _pin(client)
    hints = _get(client, world, who=who).json()["auto_stopped"]
    assert len(hints) == 1
    assert hints[0]["date"] == DAY_X.isoformat()
    assert hints[0]["running"] is True
    assert hints[0]["minutes"] == 180
    assert datetime.fromisoformat(hints[0]["end_at"]) == start + timedelta(hours=3)
    with db_session_factory() as db:
        open_sleep = db.query(SleepSession).filter(SleepSession.start_at == start).one()
        assert open_sleep.end_at is None and open_sleep.end_reason is None


def test_open_sleep_within_its_limit_is_no_hint(client, world, db_session_factory):
    start = _at(DAY_X, 10)  # 2 h at 12:00, the limit is 3 h
    _make_baby(world, db_session_factory, extra=[(start, None, None, None)])
    _pin(client)
    assert _get(client, world).json()["auto_stopped"] == []


# ---------- access ----------


def test_consultant_sees_hints(client, world, db_session_factory):
    _make_baby(world, db_session_factory)
    _pin(client)
    r = _get(client, world, who="consultant")
    assert r.status_code == 200
    assert len(r.json()["long_awake"]) == 2


def test_outsider_gets_404(client, world):
    assert _get(client, world, who="stranger").status_code == 404
    r = client.get(f"/api/babies/{uuid.uuid4()}/stats/hints", headers=world.stranger)
    assert r.status_code == 404


def test_consultant_after_access_ended_gets_404(client, world, db_session_factory):
    with db_session_factory() as db:
        m = db.get(BabyMember, uuid.UUID(world.consultant_member_id))
        assert m is not None
        m.access_until = datetime.now(UTC) - timedelta(minutes=1)
        db.commit()
    assert _get(client, world, who="consultant").status_code == 404


def test_only_dashboard_windows_are_accepted(client, world):
    assert _get(client, world, 3).status_code == 422
