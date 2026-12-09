"""A consultant can't change the sleep log, ever (Yotam on PR #157, #29).

* Every sleep-log write path refuses a consultant with 403 and changes nothing: start, stop
  (WAKE UP, also with tags), add by hand, add several, edit (times, note, #154's where/how
  tags), delete, reopen, undo a double tap.
* Every write route under ``/api/babies/{baby_id}/sleep`` is declared with
  ``write_access`` (parents only), so a write path added later is covered
  too or fails here.
* Their reads never close an overdue sleep: ``tests/test_auto_stop.py``.

Synthetic babies only.
"""

import importlib
import pkgutil
from collections.abc import Callable
from datetime import timedelta
from typing import Any

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from baby_sleep import routers as routers_pkg
from baby_sleep.deps import write_access
from baby_sleep.models import SleepSession
from tests.conftest import ClockAt, World, stats_rows, today_at

# 14:00 Israel time today, a fixed time of day (#202).
NOW = today_at(14)


@pytest.fixture(autouse=True)
def _fixed_time_of_day(clock_at: ClockAt) -> None:
    """The app's clock reads ``NOW`` when each test starts (#202): with the real clock, a
    sleep started 2 h before a ``NOW`` read when the file was loaded can begin before 07:00
    (a night) and already be past the 09:00 night cap when the test runs."""
    clock_at(NOW)


H = timedelta(hours=1)


def _snapshot(factory: sessionmaker[Session], baby_id: str) -> tuple[Any, ...]:
    """Every sleep of the baby with every column, and its stats rows."""
    with factory() as db:
        rows = db.scalars(select(SleepSession).order_by(SleepSession.start_at)).all()
        cols = [c.name for c in SleepSession.__table__.columns]
        sleeps = tuple(tuple(getattr(r, c) for c in cols) for r in rows)
        return sleeps, tuple(stats_rows(db, baby_id))


@pytest.fixture
def log(client: TestClient, world: World) -> dict[str, str]:
    """A finished sleep (the most recent one, short enough to undo) and an older one."""
    base = f"/api/babies/{world.baby_id}/sleep"
    older = client.post(
        base,
        json={"start_at": (NOW - 9 * H).isoformat(), "end_at": (NOW - 8 * H).isoformat()},
        headers=world.mom,
    ).json()["id"]
    r = client.post(f"{base}/start", json={"at": (NOW - 2 * H).isoformat()}, headers=world.mom)
    latest = r.json()["id"]
    end = NOW - 2 * H + timedelta(seconds=30)
    assert client.post(f"{base}/stop", json={"at": end.isoformat()}, headers=world.mom).is_success
    return {"base": base, "older": older, "latest": latest}


WRITES: dict[str, Callable[[TestClient, dict[str, str], dict[str, str]], Any]] = {
    "start": lambda c, ids, h: c.post(f"{ids['base']}/start", headers=h),
    "start at a time": lambda c, ids, h: c.post(
        f"{ids['base']}/start", json={"at": (NOW - H).isoformat()}, headers=h
    ),
    "stop": lambda c, ids, h: c.post(f"{ids['base']}/stop", headers=h),
    "add by hand": lambda c, ids, h: c.post(
        ids["base"],
        json={"start_at": (NOW - 5 * H).isoformat(), "end_at": (NOW - 4 * H).isoformat()},
        headers=h,
    ),
    "add several": lambda c, ids, h: c.post(
        f"{ids['base']}/bulk",
        json={
            "rows": [{"start_at": (NOW - 5 * H).isoformat(), "end_at": (NOW - 4 * H).isoformat()}]
        },
        headers=h,
    ),
    "edit the end": lambda c, ids, h: c.patch(
        f"{ids['base']}/{ids['older']}", json={"end_at": (NOW - 7 * H).isoformat()}, headers=h
    ),
    "edit the note": lambda c, ids, h: c.patch(
        f"{ids['base']}/{ids['older']}", json={"notes": "from the consultant"}, headers=h
    ),
    "edit the where/how tags (#154)": lambda c, ids, h: c.patch(
        f"{ids['base']}/{ids['older']}",
        json={"fell_asleep_where": "crib", "fell_asleep_how": "rocked"},
        headers=h,
    ),
    "stop with tags (#154)": lambda c, ids, h: c.post(
        f"{ids['base']}/stop", json={"fell_asleep_where": "stroller"}, headers=h
    ),
    "delete": lambda c, ids, h: c.delete(f"{ids['base']}/{ids['older']}", headers=h),
    "reopen": lambda c, ids, h: c.post(f"{ids['base']}/{ids['latest']}/reopen", headers=h),
    "undo a double tap": lambda c, ids, h: c.post(
        f"{ids['base']}/{ids['latest']}/discard", headers=h
    ),
}


@pytest.mark.parametrize("path", sorted(WRITES))
def test_a_consultant_is_refused_on_every_sleep_log_write(
    client: TestClient,
    world: World,
    db_session_factory: sessionmaker[Session],
    log: dict[str, str],
    path: str,
) -> None:
    before = _snapshot(db_session_factory, world.baby_id)
    r = WRITES[path](client, log, world.consultant)
    assert r.status_code == 403, r.text
    assert r.json()["detail"] == "Parents only"
    assert _snapshot(db_session_factory, world.baby_id) == before


@pytest.mark.parametrize("path", sorted(WRITES))
def test_the_same_writes_work_for_a_parent(
    client: TestClient, world: World, log: dict[str, str], path: str
) -> None:
    """So the 403 above is the role, not a bad request."""
    r = WRITES[path](client, log, world.dad)
    assert r.status_code < 300 or r.status_code == 409, r.text


def _all_routes() -> list[APIRoute]:
    """Every API route of every router module (the app includes them lazily, so they are
    read from the routers themselves)."""
    routes: list[APIRoute] = []
    for info in pkgutil.iter_modules(routers_pkg.__path__):
        module = importlib.import_module(f"{routers_pkg.__name__}.{info.name}")
        router = getattr(module, "router", None)
        if router is not None:
            routes += [r for r in router.routes if isinstance(r, APIRoute)]
    return routes


def test_every_sleep_write_route_is_for_parents_only() -> None:
    routes = [
        r
        for r in _all_routes()
        if r.path.startswith("/api/babies/{baby_id}/sleep")
        and r.methods - {"GET", "HEAD", "OPTIONS"}
    ]
    checked = {(m, r.path) for r in routes for m in r.methods}
    assert {
        ("POST", "/api/babies/{baby_id}/sleep/start"),
        ("POST", "/api/babies/{baby_id}/sleep/bulk"),
        ("PATCH", "/api/babies/{baby_id}/sleep/{sleep_id}"),
        ("DELETE", "/api/babies/{baby_id}/sleep/{sleep_id}"),
    } <= checked
    for r in routes:
        calls = {d.call for d in r.dependant.dependencies}
        assert write_access in calls, f"{r.methods} {r.path} is not parents-only"
