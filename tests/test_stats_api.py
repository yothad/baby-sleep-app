"""Stats API (#31): GET /api/babies/{id}/stats?days=7|14|30.

The API must only *expose* what ``sleepstats`` computes, so every number here is compared
with ``sleepstats`` output computed in the test itself (``window_summaries`` and
``load_daily``) and with the chatbot's synthetic babies (``chateval/scenarios.py``), never
with hard-coded sleep numbers. That keeps these tests valid when the sleep definitions
change (e.g. the fixed night window in #10).
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from baby_sleep.chateval.scenarios import LAST_NIGHT, NOW, SCENARIOS, TZ
from baby_sleep.chateval.scenarios import World as ScenarioWorld
from baby_sleep.models import Baby, BabyMember, SleepSession
from baby_sleep.routers.stats import get_now
from baby_sleep.sleepstats.store import load_daily, recompute_all, window_summaries
from tests.conftest import World


@pytest.fixture
def frozen_now(client: TestClient) -> datetime:
    """Pin the API's clock to the scenarios' clock, so results are the same any day."""
    client.app.dependency_overrides[get_now] = lambda: NOW  # type: ignore[attr-defined]
    return NOW


def _load_scenario(
    sid: str,
    scenarios: ScenarioWorld,
    world: World,
    db_session_factory: sessionmaker[Session],
    shift: timedelta = timedelta(0),
) -> None:
    """Copy one synthetic baby's sleeps onto the test baby (Gili) and rebuild its stats.

    ``shift`` (whole days) moves every sleep forward, e.g. to make the data recent.
    """
    sc = SCENARIOS[sid]
    src_baby = scenarios.baby(sc)
    sleeps = scenarios.db.scalars(
        select(SleepSession).where(SleepSession.baby_id == src_baby.id)
    ).all()
    with db_session_factory() as db:
        baby = db.get(Baby, uuid.UUID(world.baby_id))
        assert baby is not None
        baby.timezone = str(TZ)
        for s in sleeps:
            db.add(
                SleepSession(
                    baby_id=baby.id,
                    start_at=s.start_at + shift,
                    end_at=s.end_at + shift if s.end_at else None,
                    source=s.source,
                    notes=s.notes,
                )
            )
        db.flush()
        recompute_all(db, baby)
        db.commit()


def _get(client: TestClient, world: World, days: Any, who: str = "mom") -> Any:
    return client.get(
        f"/api/babies/{world.baby_id}/stats", params={"days": days}, headers=getattr(world, who)
    )


# ---------- numbers: the API equals sleepstats ----------


@pytest.mark.parametrize("days", [7, 14, 30])
def test_summary_and_daily_rows_equal_sleepstats(
    client, world, db_session_factory, scenarios, frozen_now, days
):
    _load_scenario("normal14", scenarios, world, db_session_factory)
    r = _get(client, world, days)
    assert r.status_code == 200, r.text
    body = r.json()

    # Expected: computed by sleepstats in the test, on the same database.
    with db_session_factory() as db:
        baby = db.get(Baby, uuid.UUID(world.baby_id))
        assert baby is not None
        expected = next(w for w in window_summaries(db, baby, frozen_now) if w.days == days)
        rows = load_daily(db, baby.id, expected.start, expected.end)

    want = expected.model_dump(mode="json", exclude={"per_day"})
    assert body["days"] == days
    assert body["summary"] == want
    assert body["daily"] == [row.model_dump(mode="json") for row in rows]


@pytest.mark.parametrize("days", [7, 14, 30])
def test_summary_equals_the_scenario_babys_known_values(
    client, world, db_session_factory, scenarios, frozen_now, days
):
    """Same numbers as the chatbot sees for the synthetic baby (chateval/scenarios.py)."""
    _load_scenario("normal14", scenarios, world, db_session_factory)
    known = next(w for w in scenarios.summaries(SCENARIOS["normal14"]) if w.days == days)
    body = _get(client, world, days).json()

    assert body["summary"] == known.model_dump(mode="json", exclude={"per_day"})
    # Facts that don't depend on how a night is detected: the window ends with the
    # scenario's last night and spans `days` sleep days.
    assert body["summary"]["end"] == LAST_NIGHT.isoformat()
    assert body["summary"]["start"] == (LAST_NIGHT - timedelta(days=days - 1)).isoformat()
    # Daily rows: one per sleep day with data, oldest first, all inside the window.
    dates = [d["date"] for d in body["daily"]]
    assert dates == sorted(dates)
    assert len(dates) == body["summary"]["days_with_data"]
    assert dates[-1] == LAST_NIGHT.isoformat()
    assert sum(d["complete"] for d in body["daily"]) == body["summary"]["complete_days"]


@pytest.mark.parametrize("days", [7, 14, 30])
def test_summary_and_daily_rows_agree_when_the_last_night_is_days_old(
    client, world, db_session_factory, scenarios, days
):
    """Clock pinned 6 days after the last logged night (#59): ``summary`` still counts
    every day of the window, so it agrees with ``daily`` and with the value at NOW.
    Only [30] showed the bug at +6 days; [7] and [14] are kept as guards."""
    client.app.dependency_overrides[get_now] = lambda: NOW + timedelta(days=6)
    _load_scenario("normal14", scenarios, world, db_session_factory)
    known = next(w for w in scenarios.summaries(SCENARIOS["normal14"]) if w.days == days)
    body = _get(client, world, days).json()

    assert body["summary"] == known.model_dump(mode="json", exclude={"per_day"})
    assert len(body["daily"]) == body["summary"]["days_with_data"]
    assert sum(d["complete"] for d in body["daily"]) == body["summary"]["complete_days"]


def test_response_shape(client, world, db_session_factory, scenarios, frozen_now):
    _load_scenario("normal14", scenarios, world, db_session_factory)
    body = _get(client, world, 7).json()
    assert set(body) == {"days", "summary", "centers", "daily", "today"}  # centers/today: #32
    s = body["summary"]
    # medians and means, plus the complete-day counts the screen shows ("5 of 7 days complete")
    for key in (
        "days",
        "start",
        "end",
        "days_with_data",
        "complete_days",
        "bedtime_median",
        "wake_median",
        "night_sleep_mean_min",
        "nap_total_mean_min",
        "total_sleep_mean_min",
    ):
        assert key in s
    assert "per_day" not in s  # the daily rows are in "daily" instead
    day = body["daily"][0]
    for key in ("date", "complete", "bedtime", "wake_time", "night_sleep_min", "naps_count"):
        assert key in day


# ---------- empty and sparse babies ----------


def test_empty_baby_has_no_summary(client, world, frozen_now):
    r = _get(client, world, 7)
    assert r.status_code == 200
    body = r.json()
    assert {k: body[k] for k in ("days", "summary", "centers", "daily")} == {
        "days": 7,
        "summary": None,
        "centers": None,
        "daily": [],
    }
    assert body["today"]["day"] is None  # details in test_stats_card.py


def test_sparse_baby_reports_complete_days(
    client, world, db_session_factory, scenarios, frozen_now
):
    """Only 3 days logged: the 30-day window says how few days are complete."""
    _load_scenario("sparse6", scenarios, world, db_session_factory)
    known = next(w for w in scenarios.summaries(SCENARIOS["sparse6"]) if w.days == 30)
    body = _get(client, world, 30).json()
    assert body["summary"]["complete_days"] == known.complete_days
    assert body["summary"]["days_with_data"] == known.days_with_data
    assert body["summary"]["complete_days"] < 30
    assert len(body["daily"]) == known.days_with_data


def test_works_with_the_real_clock(client, world, db_session_factory, scenarios):
    """Without a pinned clock (the real `get_now`), on data that moves with the calendar.

    The scenario's sleeps are moved forward so its last night is two days ago (local
    time): that night is over at any time of day the test runs, so the window ends there.
    """
    today = datetime.now(UTC).astimezone(TZ).date()
    last_night = today - timedelta(days=2)
    shift = timedelta(days=(last_night - LAST_NIGHT).days)
    _load_scenario("normal14", scenarios, world, db_session_factory, shift=shift)
    body = _get(client, world, 7).json()
    assert body["summary"] is not None
    assert body["summary"]["end"] == last_night.isoformat()
    assert body["daily"][-1]["date"] == last_night.isoformat()
    with db_session_factory() as db:
        baby = db.get(Baby, uuid.UUID(world.baby_id))
        assert baby is not None
        expected = next(w for w in window_summaries(db, baby) if w.days == 7)
    assert body["summary"] == expected.model_dump(mode="json", exclude={"per_day"})


# ---------- the days parameter ----------


@pytest.mark.parametrize("days", [0, 1, 3, 8, 31, 365, -7, "week", ""])
def test_only_7_14_30_days_allowed(client, world, days):
    assert _get(client, world, days).status_code == 422


def test_days_defaults_to_7(client, world, frozen_now):
    r = client.get(f"/api/babies/{world.baby_id}/stats", headers=world.mom)
    assert r.status_code == 200
    assert r.json()["days"] == 7


# ---------- access ----------


def test_parents_and_active_consultant_can_read(client, world, frozen_now):
    for who in ("mom", "dad", "consultant"):
        assert _get(client, world, 14, who).status_code == 200, who


def test_outsider_gets_404(client, world):
    assert _get(client, world, 7, "stranger").status_code == 404
    # ...and can't reach it through their own baby's URL shape either
    r = client.get("/api/babies/" + str(uuid.uuid4()) + "/stats", headers=world.stranger)
    assert r.status_code == 404


def test_not_signed_in_gets_401(client, world):
    assert client.get(f"/api/babies/{world.baby_id}/stats").status_code == 401


def test_consultant_after_access_ended_gets_404(client, world, db_session_factory):
    with db_session_factory() as db:
        m = db.get(BabyMember, uuid.UUID(world.consultant_member_id))
        assert m is not None
        m.access_until = datetime.now(UTC) - timedelta(minutes=1)
        db.commit()
    assert _get(client, world, 7, "consultant").status_code == 404
