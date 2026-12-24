"""Every write that rebuilds a sleep day's stats takes the baby's sleep lock first (#299).

The stats rows of a sleep day are rebuilt by delete-then-insert (``sleepstats/store``). Two
saves of one baby rebuilding the same day at the same moment could both insert that day's
row (a 500 on ``uq_sleep_daily_stats_baby_date``) or rebuild it without the other's sleep
(stale stats). So every writer takes ``lock_baby_sleeps`` before it rebuilds, and the
writers that also lock a sleep row take that row first, then the baby (the lock order of
#300), so two of them never wait for each other.

These tests record the order in which each writer takes its locks and rebuilds the stats.
They run on SQLite too (the locks do nothing there, but the calls are made); the real race,
with two transactions at once, is in ``test_sleep_concurrent_saves.py`` (Postgres only).
Synthetic data only; every test runs at 14:00 Israel time (``clock_at``).
"""

from collections.abc import Callable
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from baby_sleep.services import auto_stop
from baby_sleep.services import sleep as sleep_service
from tests.conftest import ClockAt, World, today_at

NOW = today_at(14)


@pytest.fixture(autouse=True)
def _fixed_time_of_day(clock_at: ClockAt) -> None:
    clock_at(NOW)


def _base(world: World) -> str:
    return f"/api/babies/{world.baby_id}/sleep"


def _span(start: tuple[int, int], end: tuple[int, int]) -> dict[str, str]:
    return {"start_at": today_at(*start).isoformat(), "end_at": today_at(*end).isoformat()}


def _add(client: TestClient, world: World, body: dict[str, str]) -> str:
    r = client.post(_base(world), json=body, headers=world.mom)
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


@pytest.fixture
def events(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """What each writer does, in order: ``row`` (a sleep row locked: ``lock_again``, the
    automatic stop's ``_lock_open``, WAKE UP's locked read of the open sleep), ``baby``
    (``lock_baby_sleeps``) and ``rebuild`` (``refresh_for_change``). Recorded from the moment
    the fixture is asked for, so a test sets up its sleeps first."""
    seen: list[str] = []

    def spy(module: Any, name: str, label: str) -> None:
        # ``getattr`` with a default and ``raising=False``: a module that doesn't import the
        # function (``auto_stop`` before #299) simply never records it.
        real = getattr(module, name, None)

        def record(*args: Any, _real: Callable[..., Any] | None = real, **kwargs: Any) -> Any:
            seen.append(label)
            # Only reached when the module has the function, so ``_real`` is never None here.
            assert _real is not None
            return _real(*args, **kwargs)

        monkeypatch.setattr(module, name, record, raising=False)

    real_open = sleep_service.get_open_session

    def open_session(*args: Any, **kwargs: Any) -> Any:
        if kwargs.get("lock"):
            seen.append("row")
        return real_open(*args, **kwargs)

    monkeypatch.setattr(sleep_service, "get_open_session", open_session)
    spy(sleep_service, "lock_again", "row")
    spy(auto_stop, "_lock_open", "row")
    for module in (sleep_service, auto_stop):
        spy(module, "lock_baby_sleeps", "baby")
        spy(module, "refresh_for_change", "rebuild")
    return seen


def test_wake_up_locks_the_open_sleep_then_the_baby(
    client: TestClient, world: World, request: pytest.FixtureRequest
) -> None:
    r = client.post(
        f"{_base(world)}/start", json={"at": today_at(12).isoformat()}, headers=world.mom
    )
    assert r.status_code == 201, r.text
    seen: list[str] = request.getfixturevalue("events")
    r = client.post(f"{_base(world)}/stop", headers=world.dad)
    assert r.status_code == 200, r.text
    assert seen == ["row", "baby", "rebuild"]


def test_delete_locks_the_sleep_then_the_baby(
    client: TestClient, world: World, request: pytest.FixtureRequest
) -> None:
    sid = _add(client, world, _span((9, 0), (10, 0)))
    seen: list[str] = request.getfixturevalue("events")
    r = client.delete(f"{_base(world)}/{sid}", headers=world.dad)
    assert r.status_code == 204, r.text
    assert seen == ["row", "baby", "rebuild"]


def test_undo_locks_the_sleep_then_the_baby_before_its_checks(
    client: TestClient,
    world: World,
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The baby's lock comes before Undo's "most recent sleep" check, so a sleep added after
    it at the same moment is seen by that check."""
    mistap = today_at(13)
    sid = _add(
        client,
        world,
        {"start_at": mistap.isoformat(), "end_at": (mistap + timedelta(seconds=30)).isoformat()},
    )
    seen: list[str] = request.getfixturevalue("events")
    real_later = sleep_service.has_later_sleep

    def later(*args: Any) -> bool:
        seen.append("check")
        return real_later(*args)

    monkeypatch.setattr(sleep_service, "has_later_sleep", later)
    r = client.post(f"{_base(world)}/{sid}/discard", headers=world.dad)
    assert r.status_code == 204, r.text
    assert seen == ["row", "baby", "check", "rebuild"]


def test_automatic_stop_locks_the_sleep_then_the_baby(
    client: TestClient, world: World, request: pytest.FixtureRequest
) -> None:
    """A status read that finds the sleep overdue (started 10:00, no birth date: nap limit
    3.5 h, so stopped at 13:30) stops it under both locks."""
    r = client.post(
        f"{_base(world)}/start", json={"at": today_at(10).isoformat()}, headers=world.mom
    )
    assert r.status_code == 201, r.text
    seen: list[str] = request.getfixturevalue("events")
    r = client.get(f"{_base(world)}/status", headers=world.dad)
    assert r.status_code == 200, r.text
    assert r.json()["is_sleeping"] is False
    assert seen == ["row", "baby", "rebuild"]


def test_status_read_with_nothing_overdue_takes_no_lock(
    client: TestClient, world: World, request: pytest.FixtureRequest
) -> None:
    """The usual status read (a sleep within its limit, or none) locks nothing."""
    r = client.post(
        f"{_base(world)}/start", json={"at": today_at(13).isoformat()}, headers=world.mom
    )
    assert r.status_code == 201, r.text
    seen: list[str] = request.getfixturevalue("events")
    r = client.get(f"{_base(world)}/status", headers=world.dad)
    assert r.status_code == 200, r.text
    assert r.json()["is_sleeping"] is True
    assert seen == []


def test_deleting_a_sleep_already_deleted_meanwhile_is_204(
    client: TestClient, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both parents delete the same sleep at the same moment: the second finds it gone once
    it has its lock. It is gone, as they both asked, so both get 204 (as before #299) and
    nothing more is rebuilt. Here the other delete is played by removing the row between the
    router's read and the lock."""
    sid = _add(client, world, _span((9, 0), (10, 0)))
    real_lock_again = sleep_service.lock_again

    def gone_meanwhile(db: Any, session: Any) -> Any:
        db.delete(session)
        db.commit()
        return real_lock_again(db, session)

    monkeypatch.setattr(sleep_service, "lock_again", gone_meanwhile)
    r = client.delete(f"{_base(world)}/{sid}", headers=world.dad)
    assert r.status_code == 204, r.text
