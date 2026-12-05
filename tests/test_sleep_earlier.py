"""Logging a sleep late: "fell asleep / woke up X minutes ago", and fixing the start of a
sleep that is still going (issue #17).

The phone app's "Earlier…" sheet and the "Edit start time" button send exactly these
requests, so these tests pin down the API behaviour the screen relies on:
- ``POST /start`` and ``POST /stop`` with ``at`` = now minus N minutes;
- ``PATCH /{id}`` with only ``start_at`` on an ongoing sleep keeps it ongoing;
- clashes come back as 409 with a message the app shows as is.
"""

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from tests.conftest import World


def _minutes_ago(n: int) -> str:
    """An ISO timestamp n minutes before now (UTC), like the app sends."""
    return (datetime.now(UTC) - timedelta(minutes=n)).isoformat()


def _parse(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _base(world: World) -> str:
    return f"/api/babies/{world.baby_id}/sleep"


def test_start_a_sleep_fifteen_minutes_ago(client: TestClient, world: World) -> None:
    at = _minutes_ago(15)
    r = client.post(f"{_base(world)}/start", json={"at": at}, headers=world.mom)
    assert r.status_code == 201, r.text
    assert _parse(r.json()["start_at"]) == _parse(at)

    status = client.get(f"{_base(world)}/status", headers=world.dad).json()
    assert status["is_sleeping"] is True
    assert _parse(status["current"]["start_at"]) == _parse(at)


def test_wake_up_ten_minutes_ago(client: TestClient, world: World) -> None:
    client.post(f"{_base(world)}/start", json={"at": _minutes_ago(40)}, headers=world.mom)
    r = client.post(f"{_base(world)}/stop", json={"at": _minutes_ago(10)}, headers=world.dad)
    assert r.status_code == 200, r.text
    assert round(r.json()["duration_minutes"]) == 30

    status = client.get(f"{_base(world)}/status", headers=world.mom).json()
    assert status["is_sleeping"] is False
    assert _parse(status["last_woke_at"]) == _parse(r.json()["end_at"])


def test_edit_start_of_ongoing_sleep_keeps_it_running(client: TestClient, world: World) -> None:
    sleep = client.post(f"{_base(world)}/start", headers=world.mom).json()
    earlier = _minutes_ago(20)

    r = client.patch(f"{_base(world)}/{sleep['id']}", json={"start_at": earlier}, headers=world.dad)
    assert r.status_code == 200, r.text
    assert r.json()["end_at"] is None
    assert _parse(r.json()["start_at"]) == _parse(earlier)

    status = client.get(f"{_base(world)}/status", headers=world.mom).json()
    assert status["is_sleeping"] is True
    assert status["current"]["id"] == sleep["id"]
    assert _parse(status["current"]["start_at"]) == _parse(earlier)


def test_only_parents_of_this_baby_can_edit_the_start(client: TestClient, world: World) -> None:
    sleep = client.post(f"{_base(world)}/start", headers=world.mom).json()
    body = {"start_at": _minutes_ago(20)}
    url = f"{_base(world)}/{sleep['id']}"
    assert client.patch(url, json=body, headers=world.consultant).status_code == 403
    assert client.patch(url, json=body, headers=world.stranger).status_code == 404


def test_start_before_the_last_wake_up_is_an_overlap(client: TestClient, world: World) -> None:
    client.post(f"{_base(world)}/start", json={"at": _minutes_ago(60)}, headers=world.mom)
    client.post(f"{_base(world)}/stop", json={"at": _minutes_ago(20)}, headers=world.mom)

    r = client.post(f"{_base(world)}/start", json={"at": _minutes_ago(30)}, headers=world.mom)
    assert r.status_code == 409
    assert r.json()["detail"] == "Overlaps an existing sleep entry"


def test_wake_up_before_the_sleep_started_is_rejected(client: TestClient, world: World) -> None:
    client.post(f"{_base(world)}/start", json={"at": _minutes_ago(5)}, headers=world.mom)
    r = client.post(f"{_base(world)}/stop", json={"at": _minutes_ago(15)}, headers=world.mom)
    assert r.status_code == 409
    assert r.json()["detail"] == "Wake-up time must be after the sleep start"
    # The sleep is still running.
    assert client.get(f"{_base(world)}/status", headers=world.mom).json()["is_sleeping"] is True


def test_moving_an_ongoing_start_into_the_previous_sleep_is_an_overlap(
    client: TestClient, world: World
) -> None:
    client.post(f"{_base(world)}/start", json={"at": _minutes_ago(90)}, headers=world.mom)
    client.post(f"{_base(world)}/stop", json={"at": _minutes_ago(30)}, headers=world.mom)
    sleep = client.post(f"{_base(world)}/start", headers=world.mom).json()

    r = client.patch(
        f"{_base(world)}/{sleep['id']}", json={"start_at": _minutes_ago(45)}, headers=world.mom
    )
    assert r.status_code == 409
    assert r.json()["detail"] == "Overlaps an existing sleep entry"


def test_start_in_the_future_is_rejected(client: TestClient, world: World) -> None:
    future = (datetime.now(UTC) + timedelta(minutes=10)).isoformat()
    r = client.post(f"{_base(world)}/start", json={"at": future}, headers=world.mom)
    assert r.status_code == 409
    assert r.json()["detail"] == "Start time cannot be in the future"
