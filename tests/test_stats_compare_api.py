"""Week comparison API (#34): GET /api/babies/{id}/stats/compare.

The endpoint only exposes ``sleepstats.compare.compare_week``; every number is checked
against that function run in the test on the same database, and the direction against
the chatbot's synthetic babies whose trend is known by construction
(``chateval/scenarios.py``: ``drift_later8`` goes to bed ~3 min later each day,
``fewer_wakings9`` loses ~0.1 waking a night each day). Thresholds: ``test_week_compare.py``.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from baby_sleep.chateval.scenarios import LAST_NIGHT, NOW
from baby_sleep.models import Baby, BabyMember
from baby_sleep.routers.stats import get_now
from baby_sleep.sleepstats.compare import compare_week
from baby_sleep.sleepstats.store import find_last_night, load_daily, window_summaries
from tests.conftest import World
from tests.test_stats_api import _load_scenario


@pytest.fixture
def frozen_now(client: TestClient) -> datetime:
    client.app.dependency_overrides[get_now] = lambda: NOW  # type: ignore[attr-defined]
    return NOW


def _get(client: TestClient, world: World, who: str = "mom") -> Any:
    return client.get(f"/api/babies/{world.baby_id}/stats/compare", headers=getattr(world, who))


def _by(body: dict[str, Any], against: str) -> dict[str, Any]:
    return next(c for c in body["week"]["comparisons"] if c["against"] == against)


def _change(body: dict[str, Any], against: str, metric: str) -> dict[str, Any]:
    return next(ch for ch in _by(body, against)["changes"] if ch["metric"] == metric)


@pytest.mark.parametrize("sid", ["normal14", "drift_later8", "fewer_wakings9"])
def test_equals_sleepstats(client, world, db_session_factory, scenarios, frozen_now, sid):
    _load_scenario(sid, scenarios, world, db_session_factory)
    r = _get(client, world)
    assert r.status_code == 200, r.text
    with db_session_factory() as db:
        rows = load_daily(db, uuid.UUID(world.baby_id), LAST_NIGHT - timedelta(days=29), LAST_NIGHT)
    want = compare_week(rows, LAST_NIGHT).model_dump(mode="json")
    assert r.json() == {"week": want}
    # This week is the 7-day summary's window, ending with the last completed night.
    week = r.json()["week"]
    assert (week["start"], week["end"]) == (
        (LAST_NIGHT - timedelta(days=6)).isoformat(),
        LAST_NIGHT.isoformat(),
    )


def test_this_week_matches_the_7_and_30_day_summaries(
    client, world, db_session_factory, scenarios, frozen_now
):
    """The values compared are the very numbers GET /stats shows for 7 and 30 days."""
    _load_scenario("drift_later8", scenarios, world, db_session_factory)
    body = _get(client, world).json()
    s7 = client.get(f"/api/babies/{world.baby_id}/stats?days=7", headers=world.mom).json()
    s30 = client.get(f"/api/babies/{world.baby_id}/stats?days=30", headers=world.mom).json()
    bed = _change(body, "last_30_days", "bedtime")
    assert bed["current"] == s7["summary"]["bedtime_median"]
    assert bed["baseline"] == s30["summary"]["bedtime_median"]
    night = _change(body, "previous_week", "night_sleep_min")
    assert night["current"] == s7["summary"]["night_sleep_mean_min"]
    assert _by(body, "last_30_days")["complete_days"] == s30["summary"]["complete_days"]


def test_later_bedtimes_read_as_later(client, world, db_session_factory, scenarios, frozen_now):
    """~3 min later a night: ~21 min a week, more against the month."""
    _load_scenario("drift_later8", scenarios, world, db_session_factory)
    body = _get(client, world).json()
    for against in ("previous_week", "last_30_days"):
        bed = _change(body, against, "bedtime")
        assert bed["direction"] == "up", (against, bed)
        assert bed["diff"] >= 15


def test_fewer_wakings_read_as_fewer(client, world, db_session_factory, scenarios, frozen_now):
    _load_scenario("fewer_wakings9", scenarios, world, db_session_factory)
    body = _get(client, world).json()
    for against in ("previous_week", "last_30_days"):
        w = _change(body, against, "night_wakings")
        assert w["direction"] == "down", (against, w)
        assert w["diff"] <= -0.5


def test_sparse_baby_is_not_compared(client, world, db_session_factory, scenarios, frozen_now):
    """Only 3 days logged: no directions, just how many days are complete."""
    _load_scenario("sparse6", scenarios, world, db_session_factory)
    week = _get(client, world).json()["week"]
    assert week["complete_days"] < week["min_complete_days"] == 4
    for c in week["comparisons"]:
        assert c["enough_data"] is False
        assert c["changes"] == []


def test_empty_baby_has_no_week(client, world, frozen_now):
    r = _get(client, world)
    assert r.status_code == 200
    assert r.json() == {"week": None}


# ---------- access: read_access ----------


def test_parents_and_active_consultant_can_read(client, world, frozen_now):
    for who in ("mom", "dad", "consultant"):
        assert _get(client, world, who).status_code == 200, who


def test_outsider_gets_404(client, world):
    assert _get(client, world, "stranger").status_code == 404
    r = client.get(f"/api/babies/{uuid.uuid4()}/stats/compare", headers=world.stranger)
    assert r.status_code == 404


def test_not_signed_in_gets_401(client, world):
    assert client.get(f"/api/babies/{world.baby_id}/stats/compare").status_code == 401


def test_consultant_after_access_ended_gets_404(client, world, db_session_factory):
    with db_session_factory() as db:
        m = db.get(BabyMember, uuid.UUID(world.consultant_member_id))
        assert m is not None
        m.access_until = datetime.now(UTC) - timedelta(minutes=1)
        db.commit()
    assert _get(client, world, "consultant").status_code == 404


def test_other_babys_data_is_not_mixed_in(client, world, db_session_factory, scenarios, frozen_now):
    """The stranger's own baby has no data, even though Gili does."""
    _load_scenario("normal14", scenarios, world, db_session_factory)
    r = client.get(f"/api/babies/{world.other_baby_id}/stats/compare", headers=world.stranger)
    assert r.status_code == 200
    assert r.json() == {"week": None}


def test_weeks_end_where_every_window_ends(client, world, db_session_factory, scenarios):
    """``find_last_night`` (used by the comparison) is where ``window_summaries`` end,
    also when the last logged night is days old (#59)."""
    _load_scenario("normal14", scenarios, world, db_session_factory)
    for now in (NOW, NOW + timedelta(days=6)):
        with db_session_factory() as db:
            baby = db.get(Baby, uuid.UUID(world.baby_id))
            assert baby is not None
            assert find_last_night(db, baby, now) == window_summaries(db, baby, now)[0].end
            assert find_last_night(db, baby, now) == LAST_NIGHT
