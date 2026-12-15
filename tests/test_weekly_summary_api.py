"""Weekly summary API (#23): GET /api/babies/{id}/stats/weekly.

The page shows the last 7 sleep days next to the 7 before them. The endpoint only puts
together what ``sleepstats`` already computes, so every number is checked against the
existing endpoints for the same window:

* ``this_week`` is exactly the ``summary`` of ``GET /stats?days=7``;
* ``previous_week`` is ``summarize()`` over the 7 days before it, and its values are the
  ``baseline`` values ``GET /stats/compare`` compares against;
* ``changes`` is ``GET /stats/compare``'s "vs last week" comparison, unchanged.

The week's comments are those on a sleep of the week's sleep days (by the one day rule,
``label_sleeps``) and the general notes written during those days (07:00 to 07:00).
"""

import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from baby_sleep.chateval.scenarios import LAST_NIGHT, NOW, TZ
from baby_sleep.models import (
    Baby,
    BabyMember,
    Comment,
    SleepDailyStats,
    SleepSession,
    SleepSource,
    User,
)
from baby_sleep.routers.stats import get_now
from baby_sleep.sleepstats.store import load_daily, recompute_all
from baby_sleep.sleepstats.windows import summarize
from tests.conftest import World
from tests.test_stats_api import _load_scenario

WEEK_START = LAST_NIGHT - timedelta(days=6)


@pytest.fixture
def frozen_now(client: TestClient) -> datetime:
    client.app.dependency_overrides[get_now] = lambda: NOW  # type: ignore[attr-defined]
    return NOW


def _get(client: TestClient, world: World, who: str = "mom") -> Any:
    return client.get(f"/api/babies/{world.baby_id}/stats/weekly", headers=getattr(world, who))


def _local(d: date, hh: int, mm: int = 0) -> datetime:
    """``d`` at hh:mm on the baby's clock, as UTC."""
    return datetime.combine(d, time(hh, mm), tzinfo=TZ).astimezone(UTC)


# ---------- numbers: the same as /stats and /stats/compare ----------


@pytest.mark.parametrize("sid", ["normal14", "drift_later8", "fewer_wakings9"])
def test_this_week_is_the_7_day_summary(
    client, world, db_session_factory, scenarios, frozen_now, sid
):
    _load_scenario(sid, scenarios, world, db_session_factory)
    r = _get(client, world)
    assert r.status_code == 200, r.text
    body = r.json()
    s7 = client.get(f"/api/babies/{world.baby_id}/stats?days=7", headers=world.mom).json()
    assert body["this_week"] == s7["summary"]
    assert (body["this_week"]["start"], body["this_week"]["end"]) == (
        WEEK_START.isoformat(),
        LAST_NIGHT.isoformat(),
    )


@pytest.mark.parametrize("sid", ["normal14", "drift_later8", "sparse6"])
def test_previous_week_is_summarize_of_the_7_days_before(
    client, world, db_session_factory, scenarios, frozen_now, sid
):
    _load_scenario(sid, scenarios, world, db_session_factory)
    body = _get(client, world).json()
    end = LAST_NIGHT - timedelta(days=7)
    with db_session_factory() as db:
        rows = load_daily(db, uuid.UUID(world.baby_id), end - timedelta(days=6), end)
    want = summarize(rows, end, 7).model_dump(mode="json", exclude={"per_day"})
    assert body["previous_week"] == want


def test_changes_are_the_compare_apis_vs_last_week(
    client, world, db_session_factory, scenarios, frozen_now
):
    """The plain-words changes are /stats/compare's own, and the previous week's numbers
    are the very baselines it compares against."""
    _load_scenario("drift_later8", scenarios, world, db_session_factory)
    body = _get(client, world).json()
    cmp = client.get(f"/api/babies/{world.baby_id}/stats/compare", headers=world.mom).json()
    vs_last = next(c for c in cmp["week"]["comparisons"] if c["against"] == "previous_week")
    assert body["changes"] == vs_last
    attr = {
        "bedtime": "bedtime_median",
        "wake_time": "wake_median",
        "night_sleep_min": "night_sleep_mean_min",
        "night_wakings": "wakings_mean",
        "nap_min_total": "nap_total_mean_min",
        "total_sleep_min": "total_sleep_mean_min",
    }
    assert vs_last["changes"], "drift_later8 has enough days to compare"
    for ch in vs_last["changes"]:
        assert body["previous_week"][attr[ch["metric"]]] == ch["baseline"], ch["metric"]
        assert body["this_week"][attr[ch["metric"]]] == ch["current"], ch["metric"]


def test_sparse_week_says_how_many_days_are_complete(
    client, world, db_session_factory, scenarios, frozen_now
):
    _load_scenario("sparse6", scenarios, world, db_session_factory)
    body = _get(client, world).json()
    assert body["this_week"]["complete_days"] < 3
    assert body["changes"]["enough_data"] is False
    assert body["changes"]["changes"] == []


def test_empty_baby_has_no_weeks(client, world, frozen_now):
    r = _get(client, world)
    assert r.status_code == 200
    assert r.json() == {
        "this_week": None,
        "previous_week": None,
        "changes": None,
        "comments": [],
        "more_comments": 0,
    }


# ---------- the week's comments ----------


def _sleep_starting(db: Session, baby_id: uuid.UUID, d: date, lo: int, hi: int) -> SleepSession:
    """The first sleep that starts on local date ``d`` between hh ``lo`` and ``hi``."""
    for s in db.scalars(select(SleepSession).where(SleepSession.baby_id == baby_id)):
        local = s.start_at.astimezone(TZ)
        if local.date() == d and lo <= local.hour < hi:
            return s
    raise AssertionError(f"no sleep on {d} between {lo} and {hi}")


def _add_comment(
    db: Session, baby_id: uuid.UUID, author: User, body: str, at: datetime, sleep_id=None
) -> None:
    db.add(
        Comment(
            baby_id=baby_id,
            author_id=author.id,
            body=body,
            created_at=at,
            sleep_session_id=sleep_id,
        )
    )


def test_comments_of_the_week_only(client, world, db_session_factory, scenarios, frozen_now):
    _load_scenario("normal14", scenarios, world, db_session_factory)
    baby_id = uuid.UUID(world.baby_id)
    with db_session_factory() as db:
        mom = db.scalars(select(User).where(User.email == "mom@x.com")).one()
        cons = db.scalars(select(User).where(User.email == "consultant@x.com")).one()
        last_night = _sleep_starting(db, baby_id, LAST_NIGHT, 18, 24)
        first_nap = _sleep_starting(db, baby_id, WEEK_START, 8, 17)
        night_before = _sleep_starting(db, baby_id, WEEK_START - timedelta(days=1), 18, 24)
        later = NOW - timedelta(minutes=30)
        # On sleeps: the week's last night and first day's nap are in; the night that
        # started the evening before the week is not, whenever the comment was written.
        _add_comment(db, baby_id, mom, "last night in", later, last_night.id)
        _add_comment(db, baby_id, cons, "first nap in", later, first_nap.id)
        _add_comment(db, baby_id, mom, "night before out", later, night_before.id)
        # General notes: written during the week's sleep days (07:00 first day to 07:00
        # after the last night).
        _add_comment(db, baby_id, mom, "note too early", _local(WEEK_START, 6, 59))
        _add_comment(db, baby_id, cons, "note first", _local(WEEK_START, 7, 0))
        _add_comment(db, baby_id, mom, "note last", _local(LAST_NIGHT + timedelta(days=1), 6, 59))
        _add_comment(db, baby_id, mom, "note too late", _local(LAST_NIGHT + timedelta(days=1), 7))
        db.commit()

    comments = _get(client, world).json()["comments"]
    assert [c["body"] for c in comments] == [
        "note first",
        "first nap in",
        "note last",
        "last night in",
    ]
    by = {c["body"]: c for c in comments}
    assert by["first nap in"]["sleep_day"] == WEEK_START.isoformat()
    assert by["first nap in"]["night"] is False
    assert by["first nap in"]["author_role"] == "consultant"
    assert by["last night in"]["sleep_day"] == LAST_NIGHT.isoformat()
    assert by["last night in"]["night"] is True
    assert by["note first"]["night"] is None  # a general note, not on a sleep
    assert by["note first"]["sleep_day"] == WEEK_START.isoformat()
    assert by["note last"]["sleep_day"] == LAST_NIGHT.isoformat()
    assert by["note last"]["author_name"] == "mom"


def _early_sleep_world(db_session_factory: sessionmaker[Session], world: World, night_end: time):
    """Gili with three sleeps: the night before the week (19:00 to ``night_end`` on the
    week's first day), a sleep 05:10-05:50 on the first day, and the week's last night (so
    the week ends with LAST_NIGHT). Returns the 05:10 sleep's id."""
    baby_id = uuid.UUID(world.baby_id)
    first = WEEK_START
    with db_session_factory() as db:
        baby = db.get(Baby, baby_id)
        assert baby is not None
        baby.timezone = str(TZ)
        early = SleepSession(
            source=SleepSource.MANUAL,
            baby_id=baby_id,
            start_at=_local(first, 5, 10),
            end_at=_local(first, 5, 50),
        )
        db.add_all(
            [
                SleepSession(
                    source=SleepSource.MANUAL,
                    baby_id=baby_id,
                    start_at=_local(first - timedelta(days=1), 19),
                    end_at=datetime.combine(first, night_end, tzinfo=TZ).astimezone(UTC),
                ),
                early,
                SleepSession(
                    source=SleepSource.MANUAL,
                    baby_id=baby_id,
                    start_at=_local(LAST_NIGHT, 19),
                    end_at=_local(LAST_NIGHT + timedelta(days=1), 6, 30),
                ),
            ]
        )
        db.flush()
        recompute_all(db, baby)
        mom = db.scalars(select(User).where(User.email == "mom@x.com")).one()
        _add_comment(db, baby_id, mom, "early sleep", NOW - timedelta(minutes=5), early.id)
        db.commit()
        return early.id


def test_early_morning_nap_on_the_first_day_is_in_the_week(
    client, world, db_session_factory, frozen_now
):
    """Awake from 03:30, asleep 05:10-05:50: 100 min awake, so an early-morning nap of the
    week's first day (SLEEP_METRICS §2 rule 4a), although it starts before 07:00."""
    _early_sleep_world(db_session_factory, world, time(3, 30))
    comments = _get(client, world).json()["comments"]
    assert [(c["body"], c["sleep_day"], c["night"]) for c in comments] == [
        ("early sleep", WEEK_START.isoformat(), False)
    ]


def test_back_to_sleep_before_the_week_is_not_in_it(client, world, db_session_factory, frozen_now):
    """Awake from 04:40, asleep again at 05:10: only 30 min awake, so it is still the night
    before the week (rule 4), and its comment isn't one of the week's."""
    _early_sleep_world(db_session_factory, world, time(4, 40))
    assert _get(client, world).json()["comments"] == []


def test_only_the_newest_comments_and_how_many_more(
    client, world, db_session_factory, scenarios, frozen_now, monkeypatch
):
    monkeypatch.setattr("baby_sleep.services.weekly_summary.WEEKLY_COMMENTS_MAX", 3)
    _load_scenario("normal14", scenarios, world, db_session_factory)
    baby_id = uuid.UUID(world.baby_id)
    with db_session_factory() as db:
        mom = db.scalars(select(User).where(User.email == "mom@x.com")).one()
        for i in range(5):
            _add_comment(db, baby_id, mom, f"note {i}", _local(WEEK_START + timedelta(days=i), 9))
        db.commit()
    body = _get(client, world).json()
    assert [c["body"] for c in body["comments"]] == ["note 2", "note 3", "note 4"]
    assert body["more_comments"] == 2


def test_other_babys_comments_are_not_mixed_in(
    client, world, db_session_factory, scenarios, frozen_now
):
    _load_scenario("normal14", scenarios, world, db_session_factory)
    with db_session_factory() as db:
        mom = db.scalars(select(User).where(User.email == "mom@x.com")).one()
        _add_comment(db, uuid.UUID(world.other_baby_id), mom, "other", _local(LAST_NIGHT, 9))
        db.commit()
    assert _get(client, world).json()["comments"] == []


# ---------- access: read_access ----------


def test_parents_and_active_consultant_can_read(client, world, frozen_now):
    for who in ("mom", "dad", "consultant"):
        assert _get(client, world, who).status_code == 200, who


def test_outsider_gets_404(client, world):
    assert _get(client, world, "stranger").status_code == 404
    r = client.get(f"/api/babies/{uuid.uuid4()}/stats/weekly", headers=world.stranger)
    assert r.status_code == 404


def test_not_signed_in_gets_401(client, world):
    assert client.get(f"/api/babies/{world.baby_id}/stats/weekly").status_code == 401


def test_consultant_after_access_ended_gets_404(
    client, world, db_session_factory: sessionmaker[Session]
):
    with db_session_factory() as db:
        m = db.get(BabyMember, uuid.UUID(world.consultant_member_id))
        assert m is not None
        m.access_until = datetime.now(UTC) - timedelta(minutes=1)
        db.commit()
    assert _get(client, world, "consultant").status_code == 404


def test_reading_writes_nothing(client, world, db_session_factory, scenarios, frozen_now):
    """A read-only page: the baby's sleeps and comments are unchanged after it."""
    _load_scenario("normal14", scenarios, world, db_session_factory)
    with db_session_factory() as db:
        mom = db.scalars(select(User).where(User.email == "mom@x.com")).one()
        _add_comment(db, uuid.UUID(world.baby_id), mom, "a note", _local(LAST_NIGHT, 9))
        db.commit()
    with db_session_factory() as db:
        before = _snapshot(db, uuid.UUID(world.baby_id))
    assert _get(client, world, "consultant").status_code == 200
    with db_session_factory() as db:
        assert _snapshot(db, uuid.UUID(world.baby_id)) == before


def _snapshot(db: Session, baby_id: uuid.UUID) -> list[list[tuple[Any, ...]]]:
    """Every sleep, comment and daily stats row of the baby, as plain values."""
    tables = (
        (SleepSession, SleepSession.baby_id),
        (Comment, Comment.baby_id),
        (SleepDailyStats, SleepDailyStats.baby_id),
    )
    out = []
    for model, col in tables:
        cols = list(model.__table__.columns)
        rows = db.execute(select(*cols).where(col == baby_id)).all()
        out.append(sorted(tuple(map(str, r)) for r in rows))
    return out
