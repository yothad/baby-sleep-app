"""Times the server saves from its own clock are whole milliseconds, like a phone's (#192).

A phone sends times from JavaScript's ``Date``, which has whole milliseconds. The server's
clock has microseconds. Before #192, a wake-up saved with the server's clock ("Woke up
earlier… → Now", a WAKE UP with no time) kept them, e.g. ``…23:59:10.617299``. The app
then snaps a picked minute equal to the last wake-up to that wake-up, but the page only
holds ``…10.617``, so the start it sent was 0.299 ms before the saved end, and the
overlap check refused it. Every "now" the server saves goes through ``server_now``.
"""

from datetime import UTC, datetime, timedelta, tzinfo

import pytest
from fastapi.testclient import TestClient

from baby_sleep import clock
from baby_sleep.routers.stats import get_now
from baby_sleep.services import auto_stop, sleep
from tests.conftest import World

# A server-clock moment with microseconds, as in the issue.
ODD = datetime(2026, 12, 8, 23, 59, 10, 617299, tzinfo=UTC)


class _OddClock(datetime):
    """``datetime`` whose ``now()`` is ``ODD``."""

    @classmethod
    def now(cls, tz: tzinfo | None = None) -> datetime:  # type: ignore[override]
        return ODD.astimezone(tz) if tz else ODD.replace(tzinfo=None)


@pytest.fixture
def odd_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clock, "datetime", _OddClock)


def _whole_ms(value: datetime) -> bool:
    return value.microsecond % 1000 == 0


@pytest.mark.usefixtures("odd_clock")
def test_server_now_drops_the_microseconds() -> None:
    assert clock.server_now() == ODD.replace(microsecond=617000)


@pytest.mark.usefixtures("odd_clock")
def test_every_saved_now_comes_from_server_now() -> None:
    """The sleep service (start, stop, reopen), the prompts' clock (``get_now``: "Still
    asleep" and the automatic stop it runs first) and the automatic stop's default all
    read the same truncated clock."""
    expected = ODD.replace(microsecond=617000)
    assert sleep._now() == expected
    assert get_now() == expected
    assert auto_stop.server_now() == expected


def _js_ms(iso: str) -> str:
    """``iso`` as the page holds it: ``Date.parse`` keeps whole milliseconds only."""
    value = datetime.fromisoformat(iso)
    return value.replace(microsecond=value.microsecond // 1000 * 1000).isoformat()


def test_start_and_stop_without_a_time_save_whole_milliseconds(
    client: TestClient, world: World
) -> None:
    base = f"/api/babies/{world.baby_id}/sleep"
    started = client.post(f"{base}/start", headers=world.mom)
    assert started.status_code == 201, started.text
    stopped = client.post(f"{base}/stop", headers=world.mom)
    assert stopped.status_code == 200, stopped.text
    assert _whole_ms(datetime.fromisoformat(started.json()["start_at"]))
    assert _whole_ms(datetime.fromisoformat(stopped.json()["end_at"]))


def test_next_sleep_can_start_exactly_at_a_server_clock_wake_up(
    client: TestClient, world: World
) -> None:
    """The issue's steps: a WAKE UP with no time ("Now"), then a sleep started at that
    wake-up as the page sends it (its own minute picked, snapped to the wake-up)."""
    base = f"/api/babies/{world.baby_id}/sleep"
    start = (datetime.now(UTC) - timedelta(minutes=30)).isoformat()
    assert client.post(f"{base}/start", json={"at": start}, headers=world.mom).status_code == 201
    stopped = client.post(f"{base}/stop", headers=world.mom)
    assert stopped.status_code == 200, stopped.text
    woke = client.get(f"{base}/status", headers=world.dad).json()["last_woke_at"]

    again = client.post(f"{base}/start", json={"at": _js_ms(woke)}, headers=world.dad)
    assert again.status_code == 201, again.text
    assert datetime.fromisoformat(again.json()["start_at"]) == datetime.fromisoformat(woke)
