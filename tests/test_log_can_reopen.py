"""The log's ``can_reopen`` flag: "Still asleep: reopen" only where the server allows it (#175).

``GET /sleep`` marks each row with ``can_reopen``, worked out by the same rule as
``POST /sleep/{id}/reopen`` (``services.sleep.reopen_refusal``), so the app shows the button
exactly when the reopen would be accepted:

* only the baby's most recent sleep, finished, with nothing running;
* only before its automatic stop time (start + the age limit, or the 09:00 cap for a night,
  #157): later, a reopen would be stopped again at once, so the server refuses it;
* only for a parent (the consultant never writes).

The useful case stays: a wake-up tapped by mistake a few minutes ago.

Every test runs at 14:00 Israel time (``clock_at``, #202). The world's baby has no birth
date, so its nap limit is the longest one (3 h 30, ``tuning.AUTO_STOP_NO_AGE``).
Synthetic data only.
"""

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from tests.conftest import ClockAt, World, today_at

NOW = today_at(14)
M = timedelta(minutes=1)


@pytest.fixture(autouse=True)
def _fixed_time_of_day(clock_at: ClockAt) -> None:
    clock_at(NOW)


def _base(world: World) -> str:
    return f"/api/babies/{world.baby_id}/sleep"


def _manual(client: TestClient, world: World, start: datetime, end: datetime) -> str:
    """A finished sleep typed in by mom; returns its id."""
    body = {"start_at": start.isoformat(), "end_at": end.isoformat()}
    r = client.post(_base(world), json=body, headers=world.mom)
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def _log(client: TestClient, world: World, headers: dict[str, str] | None = None) -> list[dict]:
    r = client.get(_base(world), headers=headers or world.mom)
    assert r.status_code == 200, r.text
    return list(r.json())


def _flags(client: TestClient, world: World) -> dict[str, bool]:
    return {row["id"]: row["can_reopen"] for row in _log(client, world)}


def test_newest_sleep_past_its_automatic_stop_is_not_reopenable(
    client: TestClient, world: World
) -> None:
    """The issue's case: a 09:00-10:30 nap read at 14:00, past its stop time (12:30)."""
    sid = _manual(client, world, today_at(9), today_at(10, 30))
    assert _flags(client, world) == {sid: False}
    # And the reopen endpoint agrees.
    assert client.post(f"{_base(world)}/{sid}/reopen", headers=world.mom).status_code == 409


def test_a_wake_up_tapped_by_mistake_minutes_ago_is_reopenable(
    client: TestClient, world: World
) -> None:
    """The useful case: SLEEP at 13:20, WAKE UP tapped by mistake at 13:55."""
    older = _manual(client, world, today_at(9), today_at(10))
    r = client.post(
        f"{_base(world)}/start", json={"at": (NOW - 40 * M).isoformat()}, headers=world.mom
    )
    sid = r.json()["id"]
    assert client.post(f"{_base(world)}/stop", headers=world.mom).status_code == 200
    assert _flags(client, world) == {sid: True, older: False}
    r = client.post(f"{_base(world)}/{sid}/reopen", headers=world.mom)
    assert r.status_code == 200 and r.json()["end_at"] is None


def test_nothing_is_reopenable_while_a_sleep_runs(client: TestClient, world: World) -> None:
    done = _manual(client, world, today_at(12), today_at(12, 30))
    r = client.post(
        f"{_base(world)}/start", json={"at": (NOW - 10 * M).isoformat()}, headers=world.mom
    )
    running = r.json()["id"]
    assert _flags(client, world) == {running: False, done: False}


def test_a_sleep_the_app_stopped_automatically_is_not_reopenable(
    client: TestClient, world: World
) -> None:
    """Started at 10:00 and forgotten: the log read stops it at 13:30 (auto_limit)."""
    r = client.post(
        f"{_base(world)}/start", json={"at": today_at(10).isoformat()}, headers=world.mom
    )
    sid = r.json()["id"]
    [row] = _log(client, world)
    assert row["id"] == sid and row["end_reason"] == "auto_limit"
    assert row["can_reopen"] is False


def test_the_consultant_never_gets_reopen(client: TestClient, world: World) -> None:
    sid = _manual(client, world, NOW - 30 * M, NOW - 5 * M)
    assert _flags(client, world) == {sid: True}  # a parent may
    [row] = _log(client, world, headers=world.consultant)
    assert row["can_reopen"] is False


def test_a_log_cut_before_the_newest_sleep_offers_no_reopen(
    client: TestClient, world: World
) -> None:
    """With ``until``, the first row isn't the newest sleep: reopening it would overlap."""
    older = _manual(client, world, NOW - 60 * M, NOW - 50 * M)
    _manual(client, world, NOW - 30 * M, NOW - 5 * M)
    r = client.get(_base(world), params={"until": (NOW - 40 * M).isoformat()}, headers=world.mom)
    assert [(row["id"], row["can_reopen"]) for row in r.json()] == [(older, False)]


@pytest.mark.parametrize(
    ("start", "end"),
    [
        (today_at(13, 20), today_at(13, 55)),  # minutes ago: allowed
        (today_at(10, 31), today_at(11)),  # stop at 14:01, a minute from now: allowed
        (today_at(10, 30), today_at(11)),  # stop at 14:00, now: refused
        (today_at(9), today_at(10, 30)),  # the issue's nap: refused
        (today_at(5, 30), today_at(6, 30)),  # a resettle (night): 09:00 cap passed, refused
    ],
)
def test_the_flag_always_matches_the_reopen_endpoint(
    client: TestClient, world: World, start: datetime, end: datetime
) -> None:
    """One rule in one place: the flag says yes exactly when the reopen is accepted."""
    sid = _manual(client, world, start, end)
    [row] = _log(client, world)
    r = client.post(f"{_base(world)}/{sid}/reopen", headers=world.mom)
    assert row["can_reopen"] is (r.status_code == 200), r.text
