"""Every write to the sleep log keeps ``sleep_daily_stats`` right (CLAUDE.md rule 9).

The sleep service updates only the sleep days a change can affect
(``sleepstats/store.refresh_for_change``). These tests check, after each kind of write
through the API, that the stored rows are exactly what a full ``recompute-stats`` would
write; and that ``recompute_all`` clears the rows of a baby whose log is now empty.
Synthetic babies only.
"""

import uuid
from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from baby_sleep.models import Baby, SleepDailyStats
from baby_sleep.sleepstats.store import recompute_all
from tests.conftest import (
    ClockAt,
    World,
    assert_stats_match_recompute,
    count_stats_rows,
    today_at,
)

# Recent enough that a full recompute (which runs up to today) covers the same days.
# 14:00 Israel time today, a fixed time of day (#202).
NOW = today_at(14)


@pytest.fixture(autouse=True)
def _fixed_time_of_day(clock_at: ClockAt) -> None:
    """The app's clock reads ``NOW`` when each test starts (#202): with the real clock, a
    sleep started 2 h before a ``NOW`` read when the file was loaded can begin before 07:00
    (a night) and already be past the 09:00 night cap when the test runs."""
    clock_at(NOW)


def _base(world: World) -> str:
    return f"/api/babies/{world.baby_id}/sleep"


def _add(client: TestClient, world: World, start: datetime, minutes: int) -> str:
    body = {
        "start_at": start.isoformat(),
        "end_at": (start + timedelta(minutes=minutes)).isoformat(),
    }
    r = client.post(_base(world), json=body, headers=world.mom)
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def test_add_edit_delete_each_leave_stats_as_a_full_recompute(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    base = _base(world)
    night = _add(client, world, NOW - timedelta(days=3, hours=10), 600)
    nap = _add(client, world, NOW - timedelta(days=2, hours=5), 60)
    assert count_stats_rows(db_session_factory, world.baby_id) > 0
    assert_stats_match_recompute(db_session_factory, world.baby_id)

    # Moving a sleep to another day updates both the old days and the new ones.
    new_start = NOW - timedelta(days=1, hours=4)
    moved = {
        "start_at": new_start.isoformat(),
        "end_at": (new_start + timedelta(hours=1)).isoformat(),
    }
    r = client.patch(f"{base}/{nap}", json=moved, headers=world.dad)
    assert r.status_code == 200, r.text
    assert_stats_match_recompute(db_session_factory, world.baby_id)

    assert client.delete(f"{base}/{night}", headers=world.mom).status_code == 204
    assert_stats_match_recompute(db_session_factory, world.baby_id)


def test_start_and_stop_leave_stats_as_a_full_recompute(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    base = _base(world)
    _add(client, world, NOW - timedelta(hours=8), 90)
    start = {"at": (NOW - timedelta(hours=2)).isoformat()}
    assert client.post(f"{base}/start", json=start, headers=world.mom).status_code == 201
    assert_stats_match_recompute(db_session_factory, world.baby_id)
    assert client.post(f"{base}/stop", headers=world.dad).status_code == 200
    assert_stats_match_recompute(db_session_factory, world.baby_id)


def test_recompute_all_clears_rows_when_the_log_is_empty(
    world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """Rows left from sleeps that no longer exist are removed, and 0 days are reported."""
    baby_id = uuid.UUID(world.baby_id)
    with db_session_factory() as db:
        db.add(SleepDailyStats(baby_id=baby_id, date=date(2026, 11, 1)))
        db.commit()
    assert count_stats_rows(db_session_factory, world.baby_id) == 1
    with db_session_factory() as db:
        baby = db.get(Baby, baby_id)
        assert baby is not None
        assert recompute_all(db, baby) == 0
        db.commit()
    assert count_stats_rows(db_session_factory, world.baby_id) == 0
