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
from typing import Any

import pytest
from fastapi.testclient import TestClient

from baby_sleep.services import sleep as sleep_service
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


def _log(
    client: TestClient, world: World, headers: dict[str, str] | None = None
) -> list[dict[str, Any]]:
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
    ("start", "end", "allowed"),
    [
        (today_at(13, 20), today_at(13, 55), True),  # minutes ago
        (today_at(10, 31), today_at(11), True),  # stop at 14:01, a minute from now
        (today_at(10, 30), today_at(11), False),  # stop at 14:00, now: the boundary refuses
        (today_at(9), today_at(10, 30), False),  # the issue's nap
        (today_at(5, 30), today_at(6, 30), False),  # a resettle (night): 09:00 cap passed
    ],
)
def test_the_flag_matches_the_reopen_endpoint_at_the_boundary(
    client: TestClient,
    world: World,
    monkeypatch: pytest.MonkeyPatch,
    start: datetime,
    end: datetime,
    allowed: bool,
) -> None:
    """One rule in one place: the flag and the endpoint give the expected answer, also at
    the stop time itself (a reopen at the very stop time is refused: it would end at once).
    The rule's clock is held at exactly 14:00, so the 10:30 nap's stop time equals "now"."""
    sid = _manual(client, world, start, end)
    monkeypatch.setattr(sleep_service, "_now", lambda: NOW)
    [row] = _log(client, world)
    assert row["can_reopen"] is allowed
    r = client.post(f"{_base(world)}/{sid}/reopen", headers=world.mom)
    assert r.status_code == (200 if allowed else 409), r.text


def test_a_plain_reopen_ignores_an_earlier_review_answer(client: TestClient, world: World) -> None:
    """A nap started at 10:20 is stopped automatically at 13:50 (3 h 30); at 14:00 the parent
    answers "Was this right?" with "That's right", which sets ``reviewed_at`` (14:00). A plain
    reopen from the log is judged by the usual limit, not from that answer (``reopen_session``
    clears ``reviewed_at``), so it is past its stop time: no button, and a 409. Judged with the
    old ``reviewed_at``, the stop would move to 16:00 and the button would show."""
    base = _base(world)
    r = client.post(f"{base}/start", json={"at": today_at(10, 20).isoformat()}, headers=world.mom)
    sid = r.json()["id"]
    [row] = _log(client, world)  # the read stops it at 13:50
    assert row["end_reason"] == "auto_limit"
    body = {"sleep_id": sid, "answer": "right"}
    assert client.post(f"{base}/prompt/review", json=body, headers=world.mom).status_code == 204
    [row] = _log(client, world)
    assert row["can_reopen"] is False
    r = client.post(f"{base}/{sid}/reopen", headers=world.mom)
    assert r.status_code == 409, r.text
