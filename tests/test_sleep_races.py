"""Sleep changes that meet a change from the other phone at the same moment (#167).

Two parents share one baby, so the big button and the log's actions can collide:

* both press SLEEP at the same moment, or one reopens a sleep while the other presses SLEEP:
  the database allows one open sleep per baby (``uq_sleep_sessions_one_open_per_baby``), so
  the second write fails there, and the parent sees "already sleeping" (409), never a 500;
* one parent deletes a sleep while the other edits, reopens or undoes it: "not found";
* a few guards that only code (never a request) can reach: an unknown tag name, a WAKE UP
  "at the automatic stop time" with no time, the reopen rule without the baby.

The races are made the way ``test_access_edges.py`` makes the sign-up race: the other
parent's change is saved from a second database session just before this one writes.
Every test runs at 14:00 Israel time (``clock_at``, #202). Synthetic data only.
"""

import uuid
from collections.abc import Callable
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from baby_sleep.models import Baby, EndReason, SleepSession, SleepSource, User
from baby_sleep.services import sleep as sleep_service
from baby_sleep.services.sleep import ALREADY_SLEEPING, SleepError
from tests.conftest import ClockAt, World, assert_stats_match_recompute, today_at

NOW = today_at(14)
M = timedelta(minutes=1)


@pytest.fixture(autouse=True)
def _fixed_time_of_day(clock_at: ClockAt) -> None:
    """The app's clock reads ``NOW`` when each test starts (and ticks from there)."""
    clock_at(NOW)


def _base(world: World) -> str:
    return f"/api/babies/{world.baby_id}/sleep"


def _finished(client: TestClient, world: World, start_min_ago: int, minutes: int) -> str:
    """A finished sleep typed in by mom, starting ``start_min_ago`` minutes before now."""
    start = NOW - start_min_ago * M
    body = {"start_at": start.isoformat(), "end_at": (start + minutes * M).isoformat()}
    r = client.post(_base(world), json=body, headers=world.mom)
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def _load(db: Session, world: World) -> tuple[Baby, User]:
    """The world's baby and mom, read in ``db``."""
    baby = db.get(Baby, uuid.UUID(world.baby_id))
    mom = db.scalar(select(User).where(User.email == "mom@x.com"))
    assert baby is not None and mom is not None
    return baby, mom


def _dads_sleep_saved_first(
    factory: sessionmaker[Session], baby_id: uuid.UUID, write: Callable[[], None]
) -> Callable[[], None]:
    """Wrap ``write`` (a session's commit or flush) so that, the first time it has something
    to write, dad's SLEEP is saved from another session just before: the other phone won."""
    raced = False

    def racing_write() -> None:
        nonlocal raced
        if not raced:
            raced = True
            with factory() as other:
                other.add(
                    SleepSession(
                        baby_id=baby_id,
                        start_at=NOW - 2 * M,
                        source=SleepSource.BUTTON,
                    )
                )
                other.commit()
        write()

    return racing_write


def _open_sleeps(factory: sessionmaker[Session], baby_id: uuid.UUID) -> int:
    with factory() as db:
        rows = db.scalars(
            select(SleepSession).where(
                SleepSession.baby_id == baby_id, SleepSession.end_at.is_(None)
            )
        ).all()
        return len(rows)


# ---------- both parents press at the same moment ----------


def test_both_parents_press_sleep_at_the_same_moment(
    world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """Both phones saw "awake" and pressed SLEEP; dad's was saved first.

    Mom's insert breaks the one-open-sleep rule at commit: she gets "already sleeping"
    (the app then shows the running sleep), and only dad's sleep exists.
    """
    baby_id = uuid.UUID(world.baby_id)
    with db_session_factory() as db:
        baby, mom = _load(db, world)
        db.commit = _dads_sleep_saved_first(  # type: ignore[method-assign]
            db_session_factory, baby_id, db.commit
        )
        with pytest.raises(SleepError) as caught:
            sleep_service.start_sleep(db, baby, mom)
        assert str(caught.value) == ALREADY_SLEEPING
    assert _open_sleeps(db_session_factory, baby_id) == 1


def test_reopen_while_the_other_parent_presses_sleep(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """Mom taps "Still asleep: reopen" on a sleep that ended by mistake, while dad presses
    SLEEP on his phone; dad's was saved first.

    Reopening would make a second open sleep, so it fails at the database: mom gets "already
    sleeping", her sleep keeps its end time, and the stats rows stay as a recompute makes them.
    """
    baby_id = uuid.UUID(world.baby_id)
    sid = _finished(client, world, start_min_ago=40, minutes=30)
    with db_session_factory() as db:
        session = db.get(SleepSession, uuid.UUID(sid))
        assert session is not None
        real_flush = db.flush

        # Autoflush also calls flush (with nothing to write): race only at the reopen's own
        # write, when the cleared end time is pending.
        racing = _dads_sleep_saved_first(db_session_factory, baby_id, lambda: None)

        def flush(*args: object, **kwargs: object) -> None:
            if db.dirty:
                racing()
            real_flush(*args, **kwargs)  # type: ignore[arg-type]

        db.flush = flush  # type: ignore[method-assign]
        with pytest.raises(SleepError) as caught:
            sleep_service.reopen_session(db, session)
        assert str(caught.value) == ALREADY_SLEEPING

    with db_session_factory() as db:
        kept = db.get(SleepSession, uuid.UUID(sid))
        assert kept is not None and kept.end_at is not None
    assert _open_sleeps(db_session_factory, baby_id) == 1
    assert_stats_match_recompute(db_session_factory, world.baby_id)


# ---------- a sleep deleted on the other phone ----------


@pytest.mark.parametrize("action", ["reopen", "discard", "edit"])
def test_acting_on_a_sleep_the_other_parent_just_deleted(
    action: str, client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """Mom's request loaded the sleep, then dad's delete was saved before her change.

    Each action reads the row again under a lock first, finds it gone, and says "not found"
    (404 in the API) instead of writing to a row that no longer exists.
    """
    sid = _finished(client, world, start_min_ago=40, minutes=30)
    with db_session_factory() as db:
        session = db.get(SleepSession, uuid.UUID(sid))
        assert session is not None
        with db_session_factory() as other:  # dad's delete
            other.execute(delete(SleepSession).where(SleepSession.id == uuid.UUID(sid)))
            other.commit()
        with pytest.raises(SleepError, match="Sleep entry not found"):
            if action == "reopen":
                sleep_service.reopen_session(db, session)
            elif action == "discard":
                sleep_service.discard_session(db, session)
            else:
                sleep_service.update_session(db, session, None, None, "a note")


# ---------- guards only code can reach ----------


def test_an_unknown_tag_name_is_a_programming_error(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """The request schemas only ever send the two tag columns; any other name is a bug in the
    caller, so it stops loudly instead of setting an arbitrary column of the sleep."""
    sid = _finished(client, world, start_min_ago=40, minutes=30)
    with db_session_factory() as db:
        session = db.get(SleepSession, uuid.UUID(sid))
        assert session is not None
        with pytest.raises(ValueError, match="Not a sleep tag: end_at"):
            sleep_service.update_session(db, session, None, None, None, {"end_at": None})


def test_wake_up_at_the_limit_without_a_time_is_a_plain_wake_up(
    world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """ "At the automatic stop time" always sends that time. Without one there is nothing to
    match against the limit, so the end is a normal WAKE UP (``button``), never ``auto_limit``,
    and gets no "Was this right?"."""
    with db_session_factory() as db:
        baby, mom = _load(db, world)
        sleep_service.start_sleep(db, baby, mom, at=NOW - 20 * M)
        ended = sleep_service.stop_sleep(db, baby, mom, at=None, at_limit=True)
        assert ended.end_reason == EndReason.BUTTON


def test_reopen_rule_without_the_baby_skips_only_the_limit(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """When the baby row is gone (deleted at the same moment), there is no age or night cap to
    work out the automatic stop from; the other checks still ran, so the rule has no
    objection of its own and the reopen goes ahead."""
    sid = _finished(client, world, start_min_ago=40, minutes=30)
    with db_session_factory() as db:
        session = db.get(SleepSession, uuid.UUID(sid))
        assert session is not None
        assert sleep_service.reopen_refusal(db, None, session) is None
