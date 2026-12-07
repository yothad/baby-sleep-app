"""Undo a SLEEP → WAKE UP double tap, and reopen a sleep stopped by mistake (#76, #18).

Two endpoints, both for the most recent sleep only:

* ``POST /sleep/{id}/reopen`` clears the end time: "Still asleep: reopen" on the log's detail
  sheet (#18), and later F2 ("she was still asleep then").
* ``POST /sleep/{id}/discard`` is the toast's Undo after a big-button WAKE UP that ended a
  sleep under a minute long (#76): it deletes that seconds-long sleep, so it is never saved and
  "Naps" doesn't count it. It only accepts a finished sleep under a minute with no note and no
  comments; an open sleep of any age, a real sleep, or a sleep with a note or comments is
  refused (409).

Both follow the same access rules as stop / edit / delete (``write_access``: the baby's
parents, never the consultant), and every change leaves ``sleep_daily_stats`` exactly as a
full ``recompute-stats`` would.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from baby_sleep.models import Baby, BabyMember, SleepDailyStats
from baby_sleep.sleepstats.store import recompute_all
from tests.conftest import World

NOW = datetime.now(UTC).replace(microsecond=0)


def _base(world: World) -> str:
    return f"/api/babies/{world.baby_id}/sleep"


def _manual(client: TestClient, world: World, start: datetime, minutes: float) -> str:
    """A finished sleep typed in by mom; returns its id."""
    body = {
        "start_at": start.isoformat(),
        "end_at": (start + timedelta(minutes=minutes)).isoformat(),
    }
    r = client.post(_base(world), json=body, headers=world.mom)
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def _stats_rows(db: Session, baby_id: str) -> list[tuple[object, ...]]:
    """Every stored stats row of the baby as plain tuples, without the row id and the time
    it was written."""
    rows = db.scalars(
        select(SleepDailyStats)
        .where(SleepDailyStats.baby_id == uuid.UUID(baby_id))
        .order_by(SleepDailyStats.date)
    )
    skip = ("id", "computed_at")
    cols = [c.name for c in SleepDailyStats.__table__.columns if c.name not in skip]
    return [tuple(getattr(r, c) for c in cols) for r in rows]


def _assert_stats_match_recompute(factory: sessionmaker[Session], baby_id: str) -> None:
    """The rows the endpoint left are exactly what ``recompute-stats`` writes from scratch."""
    with factory() as db:
        after_change = _stats_rows(db, baby_id)
        baby = db.get(Baby, uuid.UUID(baby_id))
        assert baby is not None
        recompute_all(db, baby)
        db.flush()
        assert _stats_rows(db, baby_id) == after_change
        db.rollback()


# ---------- reopen ----------


def test_reopen_clears_the_end_and_matches_recompute(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    base = _base(world)
    _manual(client, world, NOW - timedelta(hours=6), 60)
    sid = _manual(client, world, NOW - timedelta(hours=2), 45)

    r = client.post(f"{base}/{sid}/reopen", headers=world.dad)
    assert r.status_code == 200, r.text
    assert r.json()["end_at"] is None and r.json()["duration_minutes"] is None

    status = client.get(f"{base}/status", headers=world.mom).json()
    assert status["is_sleeping"] is True and status["current"]["id"] == sid
    _assert_stats_match_recompute(db_session_factory, world.baby_id)

    # Stopping it again works as usual, and the stats still match.
    assert client.post(f"{base}/stop", headers=world.mom).status_code == 200
    _assert_stats_match_recompute(db_session_factory, world.baby_id)


def test_reopen_keeps_the_note_and_comments(client: TestClient, world: World) -> None:
    base = _base(world)
    body = {
        "start_at": (NOW - timedelta(hours=2)).isoformat(),
        "end_at": (NOW - timedelta(hours=1)).isoformat(),
        "notes": "synthetic note",
    }
    sid = client.post(base, json=body, headers=world.mom).json()["id"]
    c = {"body": "synthetic comment", "sleep_session_id": sid}
    assert (
        client.post(f"/api/babies/{world.baby_id}/comments", json=c, headers=world.consultant)
    ).status_code == 201

    r = client.post(f"{base}/{sid}/reopen", headers=world.mom)
    assert r.status_code == 200, r.text
    assert r.json()["notes"] == "synthetic note"
    comments = client.get(
        f"/api/babies/{world.baby_id}/comments", params={"sleep_session_id": sid}, headers=world.mom
    ).json()
    assert len(comments) == 1


def test_reopen_refuses_when_a_sleep_is_running(client: TestClient, world: World) -> None:
    base = _base(world)
    sid = _manual(client, world, NOW - timedelta(hours=3), 60)
    assert client.post(f"{base}/start", headers=world.mom).status_code == 201
    r = client.post(f"{base}/{sid}/reopen", headers=world.mom)
    assert r.status_code == 409
    assert r.json()["detail"] == "Baby is already sleeping"


def test_reopen_refuses_when_a_later_sleep_exists(client: TestClient, world: World) -> None:
    base = _base(world)
    older = _manual(client, world, NOW - timedelta(hours=5), 60)
    _manual(client, world, NOW - timedelta(hours=2), 30)
    r = client.post(f"{base}/{older}/reopen", headers=world.mom)
    assert r.status_code == 409
    assert r.json()["detail"] == "Only the most recent sleep can be reopened"


def test_reopen_refuses_a_sleep_that_is_still_open(client: TestClient, world: World) -> None:
    base = _base(world)
    sid = client.post(f"{base}/start", headers=world.mom).json()["id"]
    r = client.post(f"{base}/{sid}/reopen", headers=world.mom)
    assert r.status_code == 409
    assert r.json()["detail"] == "Baby is already sleeping"


def test_reopen_unknown_or_other_babys_sleep_is_404(client: TestClient, world: World) -> None:
    base = _base(world)
    assert client.post(f"{base}/{uuid.uuid4()}/reopen", headers=world.mom).status_code == 404
    # A sleep of another baby, through this baby's path: not found (no hint it exists).
    other = f"/api/babies/{world.other_baby_id}/sleep"
    body = {
        "start_at": (NOW - timedelta(hours=2)).isoformat(),
        "end_at": (NOW - timedelta(hours=1)).isoformat(),
    }
    sid = client.post(other, json=body, headers=world.stranger).json()["id"]
    assert client.post(f"{base}/{sid}/reopen", headers=world.mom).status_code == 404


# ---------- access: the same rules as stop / edit / delete ----------


def _end_consultant_access(factory: sessionmaker[Session], member_id: str) -> None:
    with factory() as db:
        m = db.get(BabyMember, uuid.UUID(member_id))
        assert m is not None
        m.access_until = datetime.now(UTC) - timedelta(minutes=1)
        db.commit()


@pytest.mark.parametrize("action", ["reopen", "discard"])
def test_access_matches_stop_and_edit(
    client: TestClient,
    world: World,
    db_session_factory: sessionmaker[Session],
    action: str,
) -> None:
    """Consultant: 403 like stop/edit; outsider: 404; consultant after the end date: 404.
    Mom and dad (parent and co-parent) may: see the success tests."""
    base = _base(world)
    # Under a minute, so it qualifies for discard too.
    sid = _manual(client, world, NOW - timedelta(hours=1), 0.5)
    url = f"{base}/{sid}/{action}"

    # Today a consultant can't stop or edit a sleep either.
    assert client.post(f"{base}/stop", headers=world.consultant).status_code == 403
    assert client.patch(f"{base}/{sid}", json={}, headers=world.consultant).status_code == 403
    assert client.post(url, headers=world.consultant).status_code == 403
    assert client.post(url, headers=world.stranger).status_code == 404
    _end_consultant_access(db_session_factory, world.consultant_member_id)
    assert client.post(url, headers=world.consultant).status_code == 404
    # No auth at all.
    assert client.post(url).status_code == 401

    # Nothing changed, then the co-parent can do it.
    assert len(client.get(base, headers=world.mom).json()) == 1
    assert client.post(url, headers=world.dad).status_code in (200, 204)


# ---------- discard: Undo after a SLEEP → WAKE UP double tap (#76) ----------


def test_double_tap_is_fully_undone_and_naps_unchanged(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """#76: SLEEP then WAKE UP a second later, then Undo: no sleep saved, no extra nap."""
    base = _base(world)
    _manual(client, world, NOW - timedelta(hours=4), 60)
    stats = f"/api/babies/{world.baby_id}/stats"
    today_before = client.get(stats, params={"days": 7}, headers=world.mom).json()["today"]
    log_before = client.get(base, headers=world.mom).json()
    with db_session_factory() as db:
        rows_before = _stats_rows(db, world.baby_id)

    assert client.post(f"{base}/start", headers=world.mom).status_code == 201
    stopped = client.post(f"{base}/stop", headers=world.mom)
    assert stopped.status_code == 200
    s = stopped.json()
    assert s["duration_minutes"] < 1
    # The stop answer says whether the sleep holds anything (the app offers Undo from it).
    assert s["notes"] is None and s["comment_count"] == 0

    r = client.post(f"{base}/{s['id']}/discard", headers=world.mom)
    assert r.status_code == 204, r.text
    assert client.get(base, headers=world.mom).json() == log_before
    today_after = client.get(stats, params={"days": 7}, headers=world.mom).json()["today"]
    assert today_after["day"] == today_before["day"]
    assert client.get(f"{base}/status", headers=world.mom).json()["is_sleeping"] is False
    with db_session_factory() as db:
        assert _stats_rows(db, world.baby_id) == rows_before
    _assert_stats_match_recompute(db_session_factory, world.baby_id)


@pytest.mark.parametrize("started_ago", [timedelta(0), timedelta(minutes=30), timedelta(hours=5)])
def test_discard_refuses_an_open_sleep_of_any_age(
    client: TestClient, world: World, started_ago: timedelta
) -> None:
    """Blocking 1 (review): an ongoing sleep is never removed by Undo, even one just started
    (no Undo after SLEEP) or one started hours ago (a toast left on a frozen screen)."""
    base = _base(world)
    body = {"at": (datetime.now(UTC) - started_ago).isoformat()} if started_ago else None
    sid = client.post(f"{base}/start", json=body, headers=world.mom).json()["id"]
    r = client.post(f"{base}/{sid}/discard", headers=world.mom)
    assert r.status_code == 409
    assert r.json()["detail"] == "Only a finished sleep can be undone"
    status = client.get(f"{base}/status", headers=world.mom).json()
    assert status["is_sleeping"] is True and status["current"]["id"] == sid


@pytest.mark.parametrize(("seconds", "code"), [(59, 204), (59.999, 204), (60, 409), (61, 409)])
def test_discard_one_minute_boundary(
    client: TestClient, world: World, seconds: float, code: int
) -> None:
    """Under a minute is removed; exactly a minute or more is a real sleep and stays."""
    base = _base(world)
    sid = _manual(client, world, NOW - timedelta(hours=1), seconds / 60)
    r = client.post(f"{base}/{sid}/discard", headers=world.mom)
    assert r.status_code == code, r.text
    if code == 409:
        assert r.json()["detail"] == "Only a sleep shorter than a minute can be undone"
    assert len(client.get(base, headers=world.mom).json()) == (0 if code == 204 else 1)


def test_discard_refuses_a_real_sleep(client: TestClient, world: World) -> None:
    """A 40-minute sleep stopped with the big button stays: Undo is only for a double tap."""
    base = _base(world)
    body = {"at": (NOW - timedelta(minutes=40)).isoformat()}
    sid = client.post(f"{base}/start", json=body, headers=world.mom).json()["id"]
    assert client.post(f"{base}/stop", headers=world.mom).status_code == 200
    r = client.post(f"{base}/{sid}/discard", headers=world.mom)
    assert r.status_code == 409
    assert r.json()["detail"] == "Only a sleep shorter than a minute can be undone"
    assert len(client.get(base, headers=world.mom).json()) == 1


def test_discard_refuses_a_sleep_with_a_note(client: TestClient, world: World) -> None:
    base = _base(world)
    sid = client.post(f"{base}/start", json={"notes": "synthetic"}, headers=world.mom).json()["id"]
    stopped = client.post(f"{base}/stop", headers=world.mom).json()
    assert stopped["notes"] == "synthetic"
    r = client.post(f"{base}/{sid}/discard", headers=world.mom)
    assert r.status_code == 409
    assert r.json()["detail"] == "This sleep has a note or comments"
    assert len(client.get(base, headers=world.mom).json()) == 1


def test_discard_refuses_a_sleep_with_comments(client: TestClient, world: World) -> None:
    base = _base(world)
    sid = client.post(f"{base}/start", headers=world.mom).json()["id"]
    c = {"body": "synthetic comment", "sleep_session_id": sid}
    assert (
        client.post(f"/api/babies/{world.baby_id}/comments", json=c, headers=world.consultant)
    ).status_code == 201
    # The stop answer counts the comment, so the app offers no Undo.
    stopped = client.post(f"{base}/stop", headers=world.mom).json()
    assert stopped["comment_count"] == 1
    r = client.post(f"{base}/{sid}/discard", headers=world.mom)
    assert r.status_code == 409
    assert r.json()["detail"] == "This sleep has a note or comments"
    assert len(client.get(base, headers=world.mom).json()) == 1
    comments = client.get(
        f"/api/babies/{world.baby_id}/comments", params={"sleep_session_id": sid}, headers=world.mom
    ).json()
    assert len(comments) == 1


def test_discard_refuses_an_older_sleep(client: TestClient, world: World) -> None:
    base = _base(world)
    older = _manual(client, world, NOW - timedelta(hours=5), 0.5)
    _manual(client, world, NOW - timedelta(hours=2), 30)
    r = client.post(f"{base}/{older}/discard", headers=world.mom)
    assert r.status_code == 409
    assert r.json()["detail"] == "Only the most recent sleep can be undone"


def test_discard_checks_the_row_as_saved_now(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """Blocking 2 (review): the checks run on the row re-read under a lock, not on the copy
    loaded before. A note saved by the other parent after that copy was read is seen, and
    nothing is deleted (the Postgres race with a concurrent comment is in the PR)."""
    from baby_sleep.models import SleepSession
    from baby_sleep.services import sleep as svc

    base = _base(world)
    sid = _manual(client, world, NOW - timedelta(hours=1), 0.5)
    with db_session_factory() as db:
        stale = db.get(SleepSession, uuid.UUID(sid))
        assert stale is not None and stale.notes is None
        # The other parent adds a note meanwhile (another session, committed).
        with db_session_factory() as other:
            row = other.get(SleepSession, uuid.UUID(sid))
            assert row is not None
            row.notes = "added meanwhile"
            other.commit()
        with pytest.raises(svc.SleepError, match="note or comments"):
            svc.discard_session(db, stale)
        db.rollback()
    assert len(client.get(base, headers=world.mom).json()) == 1
