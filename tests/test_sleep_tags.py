"""Where and how the baby fell asleep (#21): two optional tags on every sleep.

``fell_asleep_where`` (crib / contact / stroller / car / other) and ``fell_asleep_how``
(on_their_own / breast / bottle / rocked / other) can be set when stopping a sleep, adding one by
hand, or editing one; they come back in every sleep response and in the log. Leaving a
tag out of an edit keeps it, sending ``null`` clears it. Parents only; a consultant
reads them. Synthetic babies only.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from baby_sleep.models import BabyMember
from tests.conftest import World, assert_stats_match_recompute


def _base(world: World) -> str:
    return f"/api/babies/{world.baby_id}/sleep"


def _iso(minutes_ago: int) -> str:
    return (datetime.now(UTC) - timedelta(minutes=minutes_ago)).isoformat()


def _add(client: TestClient, world: World, **tags: str | None) -> dict:  # type: ignore[type-arg]
    body = {"start_at": _iso(120), "end_at": _iso(60), **tags}
    r = client.post(_base(world), json=body, headers=world.mom)
    assert r.status_code == 201, r.text
    return r.json()  # type: ignore[no-any-return]


def _log_row(client: TestClient, world: World, sleep_id: str, headers: dict[str, str]) -> dict:  # type: ignore[type-arg]
    r = client.get(_base(world), headers=headers)
    assert r.status_code == 200, r.text
    return next(row for row in r.json() if row["id"] == sleep_id)  # type: ignore[no-any-return]


# ---------- setting ----------


def test_a_new_sleep_has_no_tags(client: TestClient, world: World) -> None:
    s = _add(client, world)
    assert s["fell_asleep_where"] is None and s["fell_asleep_how"] is None
    row = _log_row(client, world, s["id"], world.mom)
    assert row["fell_asleep_where"] is None and row["fell_asleep_how"] is None


def test_tags_set_on_stop_appear_in_status_and_log(client: TestClient, world: World) -> None:
    base = _base(world)
    assert client.post(f"{base}/start", json={"at": _iso(30)}, headers=world.mom).status_code == 201
    r = client.post(
        f"{base}/stop",
        json={"fell_asleep_where": "crib", "fell_asleep_how": "on_their_own"},
        headers=world.dad,
    )
    assert r.status_code == 200, r.text
    assert r.json()["fell_asleep_where"] == "crib"
    assert r.json()["fell_asleep_how"] == "on_their_own"
    row = _log_row(client, world, r.json()["id"], world.mom)
    assert (row["fell_asleep_where"], row["fell_asleep_how"]) == ("crib", "on_their_own")


def test_stop_without_a_body_still_works(client: TestClient, world: World) -> None:
    """The big button sends no body; the tags are optional."""
    base = _base(world)
    client.post(f"{base}/start", json={"at": _iso(30)}, headers=world.mom)
    r = client.post(f"{base}/stop", headers=world.mom)
    assert r.status_code == 200, r.text
    assert r.json()["fell_asleep_where"] is None


def test_tags_set_on_manual_add(client: TestClient, world: World) -> None:
    s = _add(client, world, fell_asleep_where="stroller", fell_asleep_how="rocked")
    assert (s["fell_asleep_where"], s["fell_asleep_how"]) == ("stroller", "rocked")


# ---------- changing and clearing ----------


def test_edit_changes_one_tag_and_keeps_the_other(client: TestClient, world: World) -> None:
    s = _add(client, world, fell_asleep_where="car", fell_asleep_how="breast")
    r = client.patch(
        f"{_base(world)}/{s['id']}", json={"fell_asleep_where": "contact"}, headers=world.mom
    )
    assert r.status_code == 200, r.text
    assert (r.json()["fell_asleep_where"], r.json()["fell_asleep_how"]) == ("contact", "breast")


def test_edit_with_null_clears_a_tag(client: TestClient, world: World) -> None:
    s = _add(client, world, fell_asleep_where="car", fell_asleep_how="breast")
    r = client.patch(f"{_base(world)}/{s['id']}", json={"fell_asleep_how": None}, headers=world.mom)
    assert r.status_code == 200, r.text
    assert (r.json()["fell_asleep_where"], r.json()["fell_asleep_how"]) == ("car", None)


def test_editing_times_or_notes_keeps_the_tags(client: TestClient, world: World) -> None:
    s = _add(client, world, fell_asleep_where="crib", fell_asleep_how="other")
    r = client.patch(
        f"{_base(world)}/{s['id']}",
        json={"notes": "short one", "start_at": _iso(110)},
        headers=world.mom,
    )
    assert r.status_code == 200, r.text
    assert (r.json()["fell_asleep_where"], r.json()["fell_asleep_how"]) == ("crib", "other")


def test_tags_can_be_set_on_a_running_sleep(client: TestClient, world: World) -> None:
    """Any sleep, including the one in progress: the status card then shows them."""
    base = _base(world)
    started = client.post(f"{base}/start", json={"at": _iso(20)}, headers=world.mom).json()
    r = client.patch(
        f"{base}/{started['id']}", json={"fell_asleep_where": "contact"}, headers=world.mom
    )
    assert r.status_code == 200, r.text
    status = client.get(f"{base}/status", headers=world.mom).json()
    assert status["current"]["fell_asleep_where"] == "contact"
    # Stopping without tags keeps what was set.
    stopped = client.post(f"{base}/stop", headers=world.mom).json()
    assert stopped["fell_asleep_where"] == "contact"


# ---------- validation ----------


@pytest.mark.parametrize(
    "body",
    [
        {"fell_asleep_where": "sofa"},
        {"fell_asleep_how": "fed"},  # replaced by breast / bottle (Yotam, 7 Dec)
        {"fell_asleep_how": "patting"},  # not in the list
        {"fell_asleep_where": "Crib"},  # values are exact
        {"fell_asleep_how": ""},
        {"fell_asleep_where": 1},
    ],
)
def test_unknown_values_are_refused(
    client: TestClient, world: World, body: dict[str, object]
) -> None:
    s = _add(client, world)
    base = _base(world)
    assert client.patch(f"{base}/{s['id']}", json=body, headers=world.mom).status_code == 422
    manual = {"start_at": _iso(50), "end_at": _iso(40), **body}
    assert client.post(base, json=manual, headers=world.mom).status_code == 422
    client.post(f"{base}/start", json={"at": _iso(30)}, headers=world.mom)
    assert client.post(f"{base}/stop", json=body, headers=world.mom).status_code == 422


def test_unknown_fields_are_refused(client: TestClient, world: World) -> None:
    """A misspelt tag must not be silently ignored (extra="forbid")."""
    s = _add(client, world)
    r = client.patch(f"{_base(world)}/{s['id']}", json={"fell_asleep": "crib"}, headers=world.mom)
    assert r.status_code == 422


def test_database_refuses_an_unknown_value(
    world: World, db_session_factory: sessionmaker[Session], client: TestClient
) -> None:
    """The CHECK constraint guards the column even if the API is bypassed."""
    _add(client, world)  # the only sleep in this test database
    with db_session_factory() as db, pytest.raises(IntegrityError):
        db.execute(text("UPDATE sleep_sessions SET fell_asleep_where = 'sofa'"))
        db.commit()


# ---------- access ----------


def _set_access_until(
    factory: sessionmaker[Session], member_id: str, until: datetime | None
) -> None:
    with factory() as db:
        m = db.get(BabyMember, uuid.UUID(member_id))
        assert m is not None
        m.access_until = until
        db.commit()


def test_consultant_reads_the_tags_but_cannot_change_them(client: TestClient, world: World) -> None:
    s = _add(client, world, fell_asleep_where="crib")
    row = _log_row(client, world, s["id"], world.consultant)
    assert row["fell_asleep_where"] == "crib"
    r = client.patch(
        f"{_base(world)}/{s['id']}", json={"fell_asleep_where": "car"}, headers=world.consultant
    )
    assert r.status_code == 403
    assert _log_row(client, world, s["id"], world.mom)["fell_asleep_where"] == "crib"


def test_consultant_after_access_ended_sees_nothing(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    s = _add(client, world, fell_asleep_where="crib")
    _set_access_until(
        db_session_factory, world.consultant_member_id, datetime.now(UTC) - timedelta(days=1)
    )
    base = _base(world)
    assert client.get(base, headers=world.consultant).status_code == 404
    r = client.patch(
        f"{base}/{s['id']}", json={"fell_asleep_how": "bottle"}, headers=world.consultant
    )
    assert r.status_code == 404


def test_outsider_gets_404(client: TestClient, world: World) -> None:
    s = _add(client, world, fell_asleep_where="crib")
    base = _base(world)
    assert client.get(base, headers=world.stranger).status_code == 404
    r = client.patch(f"{base}/{s['id']}", json={"fell_asleep_where": "car"}, headers=world.stranger)
    assert r.status_code == 404
    # The outsider's own baby can't reach this sleep either.
    other = f"/api/babies/{world.other_baby_id}/sleep/{s['id']}"
    assert (
        client.patch(other, json={"fell_asleep_where": "car"}, headers=world.stranger).status_code
        == 404
    )
    assert _log_row(client, world, s["id"], world.mom)["fell_asleep_where"] == "crib"


def test_a_tag_only_edit_rebuilds_no_stats(
    client: TestClient,
    world: World,
    db_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each chip tap is a PATCH; it moves no time, so no stats row is rebuilt (review on #154).
    A time change still rebuilds them."""
    from baby_sleep.services import sleep as sleep_service

    s = _add(client, world)
    rebuilt: list[object] = []
    real = sleep_service.refresh_for_change
    monkeypatch.setattr(
        sleep_service,
        "refresh_for_change",
        lambda *a, **kw: rebuilt.append(a) or real(*a, **kw),
    )
    url = f"{_base(world)}/{s['id']}"
    assert (
        client.patch(url, json={"fell_asleep_where": "crib"}, headers=world.mom).status_code == 200
    )
    assert rebuilt == []
    r = client.patch(url, json={"start_at": _iso(115)}, headers=world.mom)
    assert r.status_code == 200, r.text
    assert len(rebuilt) == 1
    assert_stats_match_recompute(db_session_factory, world.baby_id)
