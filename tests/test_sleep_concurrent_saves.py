"""Saves of the same baby's sleeps at the same moment, in real concurrent transactions (#155).

Every path that checks for an overlap reads the log, then writes. Two requests that both
read before either one saved would both pass the check and save overlapping copies (QA on
PR #153: 6 identical adds at once left up to 6 copies). The fix locks the baby's row
(``sleep.lock_baby_sleeps``) before the check, so the checks of one baby run one at a time
and each sees what the one before it saved.

How the race is made: every request starts at once, and each one, after reading the log
for its check, waits for the others to have read it too (``checks_meet``). Without the lock
they all read the log before any of them saves, and the bug shows every time. With the
lock, the next request waits for the one before to commit, and then sees its sleep.

Postgres only: SQLite ignores row locks and runs one writer at a time, and the race needs
two real transactions at once (as ``test_prompts.py``'s "Add it" race, #179). Synthetic
data only; every test runs at 14:00 Israel time (``clock_at``, #202).
"""

import contextlib
import os
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from datetime import timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from baby_sleep.models import EndReason, SleepSession
from baby_sleep.services import auto_stop, sleep_bulk
from baby_sleep.services import sleep as sleep_service
from tests.conftest import ClockAt, World, assert_stats_match_recompute, today_at
from tests.test_sleep_import import _csv

pytestmark = pytest.mark.skipif(
    not os.environ.get("TEST_DATABASE_URL"), reason="a real concurrent race needs Postgres"
)

NOW = today_at(14)
M = timedelta(minutes=1)
# How long a request that has read the log waits for the others to read it too (seconds).
_MEET_WAIT = 1.0
FMT = "%Y-%m-%d %H:%M"


@pytest.fixture(autouse=True)
def _fixed_time_of_day(clock_at: ClockAt) -> None:
    clock_at(NOW)


def _span(start_h: float, end_h: float) -> dict[str, str]:
    """A finished sleep today, ``start_h`` to ``end_h`` o'clock Israel time, for the API."""
    start = today_at(0) + timedelta(hours=start_h)
    end = today_at(0) + timedelta(hours=end_h)
    return {"start_at": start.isoformat(), "end_at": end.isoformat()}


@pytest.fixture
def checks_meet(monkeypatch: pytest.MonkeyPatch) -> Callable[[int], None]:
    """``checks_meet(n)``: every overlap check (the single add, edit and SLEEP through
    ``_check_overlap``; "Add several" and the upload through ``match_rows``; a reopen through
    ``reopen_refusal``, #244) waits, after reading the log, until ``n`` requests have read it,
    or ``_MEET_WAIT`` has passed.

    Without the lock, all ``n`` requests read the log before any of them saves: the race,
    every time. With it, only one request at a time is past the lock, so the first waits
    ``_MEET_WAIT`` alone and goes on; the wait is then broken, and the others don't wait."""

    def install(n: int) -> None:
        meet = threading.Barrier(n, timeout=_MEET_WAIT)
        for module, name in (
            (sleep_service, "_check_overlap"),
            (sleep_bulk, "match_rows"),
            (sleep_service, "reopen_refusal"),
        ):
            real = getattr(module, name)

            def read_then_meet(*args: Any, _real: Any = real, **kwargs: Any) -> Any:
                out = _real(*args, **kwargs)
                # Broken: serialised, the others are waiting for the lock.
                with contextlib.suppress(threading.BrokenBarrierError):
                    meet.wait()
                return out

            monkeypatch.setattr(module, name, read_then_meet)

    return install


def _at_once(calls: list[Callable[[], Any]]) -> list[Any]:
    """Run every call in its own thread, all starting together; their results in order.

    An error inside a thread (e.g. the server's ``IntegrityError``, re-raised by the
    TestClient) is caught and stored, then the test fails with it, so the real cause shows
    instead of a ``None`` result."""
    start = threading.Barrier(len(calls), timeout=10)
    results: list[Any] = [None] * len(calls)

    def run(i: int) -> None:
        try:
            start.wait()
            results[i] = calls[i]()
        except BaseException as exc:  # stored and shown below, never swallowed
            results[i] = exc

    threads = [threading.Thread(target=run, args=(i,)) for i in range(len(calls))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not any(t.is_alive() for t in threads), "a request never finished (deadlock?)"
    errors = [r for r in results if isinstance(r, BaseException)]
    assert not errors, f"a request raised: {errors!r}"
    return results


def _count(factory: sessionmaker[Session], baby_id: str) -> int:
    with factory() as db:
        n = db.scalar(
            select(func.count()).select_from(SleepSession).where(SleepSession.baby_id == baby_id)
        )
        return int(n or 0)


def _base(baby_id: str) -> str:
    return f"/api/babies/{baby_id}/sleep"


@pytest.fixture
def post(client: TestClient, world: World) -> Iterator[Callable[..., Callable[[], Any]]]:
    """``post(path, json=..., headers=...)``: a call for ``_at_once`` that sends it."""

    def make(path: str, **kw: Any) -> Callable[[], Any]:
        kw.setdefault("headers", world.mom)
        return lambda: client.post(path, **kw)

    yield make


# ---------- Done when, point by point ----------


def test_six_identical_adds_at_once_save_one_sleep(
    world: World,
    checks_meet: Callable[[int], None],
    db_session_factory: sessionmaker[Session],
    post: Callable[..., Any],
) -> None:
    """The QA case: the same sleep sent 6 times at the same moment. One 201, five 409
    ``overlaps_existing``, no 500, one sleep in the log, and the stats as a recompute makes
    them."""
    checks_meet(6)
    rs = _at_once([post(_base(world.baby_id), json=_span(9, 10)) for _ in range(6)])
    assert sorted(r.status_code for r in rs) == [201] + [409] * 5, [r.text for r in rs]
    assert {r.json()["code"] for r in rs if r.status_code == 409} == {"overlaps_existing"}
    assert _count(db_session_factory, world.baby_id) == 1
    assert_stats_match_recompute(db_session_factory, world.baby_id)


def test_two_overlapping_different_adds_at_once(
    world: World,
    checks_meet: Callable[[int], None],
    db_session_factory: sessionmaker[Session],
    post: Callable[..., Any],
) -> None:
    """09:00-10:00 and 09:30-10:30 at the same moment: one 201, one 409."""
    checks_meet(2)
    rs = _at_once(
        [
            post(_base(world.baby_id), json=_span(9, 10)),
            post(_base(world.baby_id), json=_span(9.5, 10.5)),
        ]
    )
    assert sorted(r.status_code for r in rs) == [201, 409], [r.text for r in rs]
    assert _count(db_session_factory, world.baby_id) == 1


def test_two_touching_adds_on_the_same_day_both_save(
    world: World,
    checks_meet: Callable[[int], None],
    db_session_factory: sessionmaker[Session],
    post: Callable[..., Any],
) -> None:
    """09:00-10:00 and 10:00-11:00 at once: both are allowed (they only touch), and both
    rebuild the same day's stats row. One after the other, so no 500 from the one-row-a-day
    rule (``uq_sleep_daily_stats_baby_date``) and the row counts both sleeps."""
    checks_meet(2)
    rs = _at_once(
        [
            post(_base(world.baby_id), json=_span(9, 10)),
            post(_base(world.baby_id), json=_span(10, 11)),
        ]
    )
    assert [r.status_code for r in rs] == [201, 201], [r.text for r in rs]
    assert _count(db_session_factory, world.baby_id) == 2
    assert_stats_match_recompute(db_session_factory, world.baby_id)


def test_the_same_bulk_row_sent_at_once_is_saved_once(
    world: World,
    checks_meet: Callable[[int], None],
    db_session_factory: sessionmaker[Session],
    post: Callable[..., Any],
) -> None:
    """ "Add several" with the same one row, 4 times at once: one call adds it, the others
    find it in the log (``duplicate``, or 422 if it was told as an overlap). Never two copies."""
    checks_meet(4)
    body = {"rows": [_span(9, 10)]}
    rs = _at_once([post(f"{_base(world.baby_id)}/bulk", json=body) for _ in range(4)])
    assert all(r.status_code in (201, 422) for r in rs), [r.text for r in rs]
    statuses = [r.json()["rows"][0]["status"] for r in rs if r.status_code == 201]
    assert statuses.count("added") == 1, [r.text for r in rs]
    assert _count(db_session_factory, world.baby_id) == 1
    assert_stats_match_recompute(db_session_factory, world.baby_id)


def test_an_upload_and_an_add_of_the_same_sleep_at_once(
    world: World,
    checks_meet: Callable[[int], None],
    db_session_factory: sessionmaker[Session],
    post: Callable[..., Any],
) -> None:
    """A file with the 09:00-10:00 sleep is uploaded while the other parent adds it by hand:
    one copy. Whichever saves second either finds it a duplicate (the upload) or gets 409."""
    checks_meet(2)
    sleep = _span(9, 10)
    il = today_at(0).astimezone(
        ZoneInfo("Asia/Jerusalem")
    )  # the baby's clock, as the file writes it
    line = [(il + timedelta(hours=h)).strftime(FMT) for h in (9, 10)] + [""]
    data = _csv([line])
    upload = post(
        f"{_base(world.baby_id)}/import",
        files={"file": ("sleeps.csv", data, "application/octet-stream")},
    )
    add = post(_base(world.baby_id), json=sleep, headers=world.dad)
    r_upload, r_add = _at_once([upload, add])
    assert r_upload.status_code == 201, r_upload.text
    assert r_add.status_code in (201, 409), r_add.text
    status = r_upload.json()["rows"][0]["status"]
    assert (status, r_add.status_code) in (("added", 409), ("duplicate", 201))
    assert _count(db_session_factory, world.baby_id) == 1
    assert_stats_match_recompute(db_session_factory, world.baby_id)


def test_two_edits_moving_different_sleeps_onto_the_same_time(
    client: TestClient,
    world: World,
    checks_meet: Callable[[int], None],
    db_session_factory: sessionmaker[Session],
) -> None:
    """Mom moves one sleep and dad another onto 09:00-10:00 at the same moment. Each edit
    locks only its own sleep, so before #155 both passed: one 200, one 409 now."""
    ids = []
    for span in (_span(6, 6.5), _span(7, 7.5)):
        r = client.post(_base(world.baby_id), json=span, headers=world.mom)
        assert r.status_code == 201, r.text
        ids.append(r.json()["id"])
    checks_meet(2)  # after the two adds above, which have nothing to meet
    target = _span(9, 10)
    rs = _at_once(
        [
            lambda: client.patch(
                f"{_base(world.baby_id)}/{ids[0]}", json=target, headers=world.mom
            ),
            lambda: client.patch(
                f"{_base(world.baby_id)}/{ids[1]}", json=target, headers=world.dad
            ),
        ]
    )
    assert sorted(r.status_code for r in rs) == [200, 409], [r.text for r in rs]
    assert_stats_match_recompute(db_session_factory, world.baby_id)


def test_sleep_with_a_past_start_and_an_add_over_that_time(
    world: World,
    checks_meet: Callable[[int], None],
    db_session_factory: sessionmaker[Session],
    post: Callable[..., Any],
) -> None:
    """ "Fell asleep earlier" at 09:30 while the other parent adds 09:00-10:00: only an open
    sleep against an open one had a database guard, so both used to save. One wins now."""
    checks_meet(2)
    start = today_at(9, 30).isoformat()
    rs = _at_once(
        [
            post(f"{_base(world.baby_id)}/start", json={"at": start}),
            post(_base(world.baby_id), json=_span(9, 10), headers=world.dad),
        ]
    )
    assert sorted(r.status_code for r in rs) == [201, 409], [r.text for r in rs]
    assert _count(db_session_factory, world.baby_id) == 1


def test_adds_for_two_babies_at_once_do_not_wait_for_each_other(
    client: TestClient,
    world: World,
    db_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The lock is per baby. Each add waits after its check (holding its own baby's lock)
    until the other add has checked too: if one baby's add blocked the other's, they would
    never meet and the barrier would break (a 500)."""
    met = threading.Barrier(2, timeout=5)
    real = sleep_service._check_overlap

    def check_then_meet(*args: Any, **kwargs: Any) -> None:
        real(*args, **kwargs)
        met.wait()

    monkeypatch.setattr(sleep_service, "_check_overlap", check_then_meet)
    rs = _at_once(
        [
            lambda: client.post(_base(world.baby_id), json=_span(9, 10), headers=world.mom),
            lambda: client.post(
                _base(world.other_baby_id), json=_span(9, 10), headers=world.stranger
            ),
        ]
    )
    assert [r.status_code for r in rs] == [201, 201], [r.text for r in rs]
    assert _count(db_session_factory, world.baby_id) == 1
    assert _count(db_session_factory, world.other_baby_id) == 1


# ---------- a reopen and another save at the same moment (#244) ----------

# How long the second request waits before it starts (seconds): enough for the first one to
# reach the baby's lock, so each order is tested on purpose.
_HEAD_START = 0.3


def _later(call: Callable[[], Any]) -> Callable[[], Any]:
    """``call``, started ``_HEAD_START`` seconds after the others."""

    def run() -> Any:
        time.sleep(_HEAD_START)
        return call()

    return run


def _open_with_a_later_sleep(factory: sessionmaker[Session], baby_id: str) -> bool:
    """Whether the log has an open sleep with another sleep starting after it: the broken
    log a reopen and an add at the same moment used to leave (#244)."""
    with factory() as db:
        rows = db.scalars(select(SleepSession).where(SleepSession.baby_id == baby_id)).all()
        return any(o.end_at is None and any(r.start_at > o.start_at for r in rows) for o in rows)


@pytest.mark.parametrize("first", ["reopen", "add"])
def test_a_reopen_and_an_add_after_it_at_once(
    client: TestClient,
    world: World,
    checks_meet: Callable[[int], None],
    db_session_factory: sessionmaker[Session],
    post: Callable[..., Any],
    first: str,
) -> None:
    """Mom taps "Still asleep: reopen" on the 12:30-13:30 nap while dad adds 13:40-13:50 by
    hand. Each passed its own check before the other saved, so both used to commit: an open
    sleep with a later sleep after it. The reopen now takes the baby's lock too, so the second
    one is refused by the rules that exist:

    * the reopen first: the add gets 409 ``overlaps_existing`` (nothing after an open sleep);
    * the add first: the reopen gets 409 "Only the most recent sleep can be reopened", and the
      nap keeps its end.
    """
    r = client.post(_base(world.baby_id), json=_span(12.5, 13.5), headers=world.mom)
    assert r.status_code == 201, r.text
    nap = r.json()
    checks_meet(2)  # after the add above, which has nothing to meet
    reopen = post(f"{_base(world.baby_id)}/{nap['id']}/reopen")
    add = post(_base(world.baby_id), json=_span(13 + 40 / 60, 13 + 50 / 60), headers=world.dad)
    calls = [reopen, _later(add)] if first == "reopen" else [_later(reopen), add]
    r_reopen, r_add = _at_once(calls)
    if first == "reopen":
        assert r_reopen.status_code == 200, r_reopen.text
        assert r_reopen.json()["end_at"] is None
        assert r_add.status_code == 409, r_add.text
        assert r_add.json()["code"] == "overlaps_existing"
        assert _count(db_session_factory, world.baby_id) == 1
    else:
        assert r_add.status_code == 201, r_add.text
        assert r_reopen.status_code == 409, r_reopen.text
        assert "Only the most recent sleep can be reopened" in r_reopen.text
        assert _count(db_session_factory, world.baby_id) == 2
        with db_session_factory() as db:
            kept = db.get(SleepSession, uuid.UUID(nap["id"]))
            assert kept is not None and kept.end_at is not None  # the nap keeps its end
    assert not _open_with_a_later_sleep(db_session_factory, world.baby_id)
    assert_stats_match_recompute(db_session_factory, world.baby_id)


# ---------- WAKE UP, delete, Undo and the automatic stop with another save (#299) ----------


@pytest.fixture
def rebuilds_meet(monkeypatch: pytest.MonkeyPatch) -> Callable[[int], None]:
    """``rebuilds_meet(n)``: every stats rebuild (``refresh_for_change``, from the sleep
    service and from the automatic stop) waits, just before it runs, until ``n`` requests
    have reached it, or ``_MEET_WAIT`` has passed.

    The race of #299: two saves of one baby rebuilding the same sleep day at once. Without
    the baby's lock in both, both reach the rebuild together and both insert the day's row:
    a 500 on ``uq_sleep_daily_stats_baby_date``, every time. With it, only one request at a
    time is past the lock, so the first waits ``_MEET_WAIT`` alone and goes on, and the next
    rebuilds after it has committed (as ``checks_meet`` for the overlap check)."""

    def install(n: int) -> None:
        meet = threading.Barrier(n, timeout=_MEET_WAIT)
        for module in (sleep_service, auto_stop):
            real = module.refresh_for_change

            def meet_then_rebuild(*args: Any, _real: Any = real) -> None:
                with contextlib.suppress(threading.BrokenBarrierError):
                    meet.wait()
                _real(*args)

            monkeypatch.setattr(module, "refresh_for_change", meet_then_rebuild)

    return install


def _add_now(client: TestClient, world: World, body: dict[str, str]) -> str:
    """A sleep added before the race (by mom); its id."""
    r = client.post(_base(world.baby_id), json=body, headers=world.mom)
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def _start_at(client: TestClient, world: World, hour: float) -> str:
    """A sleep started today at ``hour`` o'clock and still open; its id."""
    at = today_at(0) + timedelta(hours=hour)
    r = client.post(f"{_base(world.baby_id)}/start", json={"at": at.isoformat()}, headers=world.mom)
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def test_a_wake_up_and_an_add_on_the_same_day_at_once(
    client: TestClient,
    world: World,
    rebuilds_meet: Callable[[int], None],
    db_session_factory: sessionmaker[Session],
) -> None:
    """Mom taps WAKE UP on the sleep started at 12:00 while dad adds the 09:00-10:00 nap he
    forgot. Both rebuild today's stats row: both succeed, and the row counts both sleeps."""
    _start_at(client, world, 12)
    rebuilds_meet(2)
    rs = _at_once(
        [
            lambda: client.post(f"{_base(world.baby_id)}/stop", headers=world.mom),
            lambda: client.post(_base(world.baby_id), json=_span(9, 10), headers=world.dad),
        ]
    )
    assert [r.status_code for r in rs] == [200, 201], [r.text for r in rs]
    assert _count(db_session_factory, world.baby_id) == 2
    assert_stats_match_recompute(db_session_factory, world.baby_id)


def test_two_deletes_on_the_same_day_at_once(
    client: TestClient,
    world: World,
    rebuilds_meet: Callable[[int], None],
    db_session_factory: sessionmaker[Session],
) -> None:
    """QA's steps on #299: mom deletes one nap and dad another nap of the same day, at the
    same moment. Both 204 (QA saw a 500 in 1 of 5 runs)."""
    first = _add_now(client, world, _span(9, 9.5))
    second = _add_now(client, world, _span(11, 11.5))
    rebuilds_meet(2)
    rs = _at_once(
        [
            lambda: client.delete(f"{_base(world.baby_id)}/{first}", headers=world.mom),
            lambda: client.delete(f"{_base(world.baby_id)}/{second}", headers=world.dad),
        ]
    )
    assert [r.status_code for r in rs] == [204, 204], [r.text for r in rs]
    assert _count(db_session_factory, world.baby_id) == 0
    assert_stats_match_recompute(db_session_factory, world.baby_id)


def test_both_parents_delete_the_same_sleep_at_once(
    client: TestClient,
    world: World,
    rebuilds_meet: Callable[[int], None],
    db_session_factory: sessionmaker[Session],
) -> None:
    """The same nap deleted from both phones: the second finds it gone once it has the lock.
    Both 204 (it is gone, as both asked), never a 500."""
    other = _add_now(client, world, _span(11, 11.5))  # so the day keeps a stats row
    nap = _add_now(client, world, _span(9, 9.5))
    rebuilds_meet(2)
    path = f"{_base(world.baby_id)}/{nap}"
    rs = _at_once(
        [
            lambda: client.delete(path, headers=world.mom),
            lambda: client.delete(path, headers=world.dad),
        ]
    )
    assert [r.status_code for r in rs] == [204, 204], [r.text for r in rs]
    with db_session_factory() as db:
        assert db.get(SleepSession, uuid.UUID(nap)) is None
        assert db.get(SleepSession, uuid.UUID(other)) is not None
    assert_stats_match_recompute(db_session_factory, world.baby_id)


def test_a_delete_and_an_add_on_the_same_day_at_once(
    client: TestClient,
    world: World,
    rebuilds_meet: Callable[[int], None],
    db_session_factory: sessionmaker[Session],
) -> None:
    """Mom deletes the 11:00 nap while dad adds 09:00-10:00: 204 and 201."""
    nap = _add_now(client, world, _span(11, 11.5))
    rebuilds_meet(2)
    rs = _at_once(
        [
            lambda: client.delete(f"{_base(world.baby_id)}/{nap}", headers=world.mom),
            lambda: client.post(_base(world.baby_id), json=_span(9, 10), headers=world.dad),
        ]
    )
    assert [r.status_code for r in rs] == [204, 201], [r.text for r in rs]
    assert _count(db_session_factory, world.baby_id) == 1
    assert_stats_match_recompute(db_session_factory, world.baby_id)


def test_an_undo_and_an_add_on_the_same_day_at_once(
    client: TestClient,
    world: World,
    rebuilds_meet: Callable[[int], None],
    db_session_factory: sessionmaker[Session],
) -> None:
    """Mom taps Undo on a 30-second mistaken sleep at 13:00 (#76) while dad adds the 09:00-10:00
    nap, earlier the same day: 204 and 201."""
    mistap = today_at(13)
    tap = _add_now(
        client,
        world,
        {"start_at": mistap.isoformat(), "end_at": (mistap + timedelta(seconds=30)).isoformat()},
    )
    rebuilds_meet(2)
    rs = _at_once(
        [
            lambda: client.post(f"{_base(world.baby_id)}/{tap}/discard", headers=world.mom),
            lambda: client.post(_base(world.baby_id), json=_span(9, 10), headers=world.dad),
        ]
    )
    assert [r.status_code for r in rs] == [204, 201], [r.text for r in rs]
    assert _count(db_session_factory, world.baby_id) == 1
    assert_stats_match_recompute(db_session_factory, world.baby_id)


def _stopped_automatically(factory: sessionmaker[Session], sleep_id: str) -> bool:
    with factory() as db:
        row = db.get(SleepSession, uuid.UUID(sleep_id))
        return row is not None and row.end_reason == EndReason.AUTO_LIMIT


def test_an_automatic_stop_and_an_add_on_the_same_day_at_once(
    client: TestClient,
    world: World,
    rebuilds_meet: Callable[[int], None],
    db_session_factory: sessionmaker[Session],
) -> None:
    """The nap started at 10:00 is overdue at 14:00 (no birth date: limit 3.5 h). Dad opens
    the app (the status read stops it) while mom adds 08:00-08:45. Both succeed, the nap is
    stopped once, and the stats match a recompute.

    The add stops an overdue sleep itself first (every parent write does, #29), under the
    sleep's row lock, so this pair was already one after the other before #299; the test
    keeps it so."""
    nap = _start_at(client, world, 10)
    rebuilds_meet(2)
    rs = _at_once(
        [
            lambda: client.get(f"{_base(world.baby_id)}/status", headers=world.dad),
            lambda: client.post(_base(world.baby_id), json=_span(8, 8.75), headers=world.mom),
        ]
    )
    assert [r.status_code for r in rs] == [200, 201], [r.text for r in rs]
    assert rs[0].json()["is_sleeping"] is False
    assert _stopped_automatically(db_session_factory, nap)
    assert _count(db_session_factory, world.baby_id) == 2
    assert_stats_match_recompute(db_session_factory, world.baby_id)


def test_an_automatic_stop_and_a_delete_on_the_same_day_at_once(
    client: TestClient,
    world: World,
    rebuilds_meet: Callable[[int], None],
    db_session_factory: sessionmaker[Session],
) -> None:
    """The same overdue nap; dad's status read stops it while mom deletes the 08:00-08:45
    sleep (a delete doesn't stop an overdue sleep first). Both rebuild today's row: 200 and
    204, and the stats match a recompute."""
    early = _add_now(client, world, _span(8, 8.75))
    nap = _start_at(client, world, 10)
    rebuilds_meet(2)
    rs = _at_once(
        [
            lambda: client.get(f"{_base(world.baby_id)}/status", headers=world.dad),
            lambda: client.delete(f"{_base(world.baby_id)}/{early}", headers=world.mom),
        ]
    )
    assert [r.status_code for r in rs] == [200, 204], [r.text for r in rs]
    assert _stopped_automatically(db_session_factory, nap)
    assert _count(db_session_factory, world.baby_id) == 1
    assert_stats_match_recompute(db_session_factory, world.baby_id)
