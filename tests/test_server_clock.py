"""Times the server saves from its own clock are whole milliseconds, like a phone's (#192).

A phone sends times from JavaScript's ``Date``, which has whole milliseconds. The server's
clock has microseconds. Before #192, a wake-up saved with the server's clock ("Woke up
earlier… → Now", a WAKE UP with no time) kept them, e.g. ``…23:59:10.617299``. The app
then snaps a picked minute equal to the last wake-up to that wake-up, but the page only
holds ``…10.617``, so the start it sent was 0.299 ms before the saved end, and the
overlap check refused it. Every "now" the server saves goes through ``server_now``.
"""

import uuid
from datetime import UTC, datetime, timedelta, tzinfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from baby_sleep import clock
from baby_sleep.models import Baby, EndReason, SleepSession, SleepSource
from baby_sleep.routers.stats import get_now
from baby_sleep.services import auto_stop, sleep
from baby_sleep.tuning import STILL_ASLEEP_EXTRA_MIN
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
    """The sleep service (start, stop, reopen) and the prompts' clock (``get_now``: "Still
    asleep" and the automatic stop it runs first) read the same truncated clock. What the
    automatic stop and "Still asleep" save is checked below, on the saved rows."""
    expected = ODD.replace(microsecond=617000)
    assert sleep._now() == expected
    assert get_now() == expected


# ---- what is saved, read back from the database (review of #213) ----
# A daytime moment (12:00:10.617299 in Israel), so the sleeps below are naps: their automatic
# stop is start + limit (a night's could land on the whole-hour 09:00 clock cap instead,
# which would hide a missing truncation).
NOON = datetime(2026, 12, 8, 10, 0, 10, 617299, tzinfo=UTC)
NOON_MS = NOON.replace(microsecond=617000)


class _NoonClock(datetime):
    """``datetime`` whose ``now()`` is ``NOON``."""

    @classmethod
    def now(cls, tz: tzinfo | None = None) -> datetime:  # type: ignore[override]
        return NOON.astimezone(tz) if tz else NOON.replace(tzinfo=None)


@pytest.fixture
def noon_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clock, "datetime", _NoonClock)


def _saved(factory: sessionmaker[Session], sid: str) -> SleepSession:
    with factory() as db:
        row = db.get(SleepSession, uuid.UUID(sid))
        assert row is not None
        return row


def _close_overdue_at(factory: sessionmaker[Session], world: World, now: datetime) -> None:
    with factory() as db:
        baby = db.get(Baby, uuid.UUID(world.baby_id))
        assert baby is not None
        assert auto_stop.close_overdue(db, baby, now=now) is not None


@pytest.mark.usefixtures("noon_clock")
def test_the_automatic_stop_saves_whole_milliseconds(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """A SLEEP with no time starts on the server's clock; its automatic stop (start + the
    nap limit) is saved with whole milliseconds too."""
    base = f"/api/babies/{world.baby_id}/sleep"
    started = client.post(f"{base}/start", headers=world.mom)
    assert started.status_code == 201, started.text
    sid = str(started.json()["id"])
    _close_overdue_at(db_session_factory, world, NOON + timedelta(days=1))
    row = _saved(db_session_factory, sid)
    assert row.start_at == NOON_MS
    assert row.end_reason == EndReason.AUTO_LIMIT and row.end_at is not None
    assert _whole_ms(row.end_at)


@pytest.mark.usefixtures("noon_clock")
def test_still_asleep_saves_whole_milliseconds(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """ "Still asleep" saves the answer's time (``reviewed_at``) from the server's clock, and
    the automatic stop counted from it (``reviewed_at`` + STILL_ASLEEP_EXTRA_MIN) keeps
    whole milliseconds."""
    # A nap stopped automatically 5 minutes ago (whole seconds, as a phone would never send
    # microseconds): its start + the nap limit is the stop time.
    stopped = NOON.replace(microsecond=0) - timedelta(minutes=5)
    with db_session_factory() as db:
        baby = db.get(Baby, uuid.UUID(world.baby_id))
        assert baby is not None
        nap = auto_stop.limits_for_sleep(baby, stopped).nap
        row = SleepSession(
            baby_id=baby.id,
            start_at=stopped - nap,
            end_at=stopped,
            source=SleepSource.BUTTON,
            end_reason=EndReason.AUTO_LIMIT,
        )
        db.add(row)
        db.commit()
        sid = str(row.id)
    r = client.post(
        f"/api/babies/{world.baby_id}/sleep/prompt/review",
        json={"sleep_id": sid, "answer": "still_asleep"},
        headers=world.mom,
    )
    assert r.status_code == 204, r.text
    reviewed = _saved(db_session_factory, sid).reviewed_at
    assert reviewed == NOON_MS and _whole_ms(reviewed)
    _close_overdue_at(db_session_factory, world, NOON + timedelta(days=1))
    end = _saved(db_session_factory, sid).end_at
    assert end == NOON_MS + timedelta(minutes=STILL_ASLEEP_EXTRA_MIN)
    assert _whole_ms(end)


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
