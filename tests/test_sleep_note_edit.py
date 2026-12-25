"""Clearing a sleep's note by editing it (#271).

The edit sheet sends ``notes: null`` when the parent empties the Notes field, and the server
used to read ``null`` as "keep", so a note could be replaced but never removed. The rule now
matches the where/how tags (``SleepTags.tag_changes``): ``notes`` left out of the PATCH keeps
the note; ``null``, ``""`` or only spaces clear it (stored as null); text replaces it.
Synthetic babies only.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from baby_sleep.models import SleepSession
from baby_sleep.services.sleep import update_session
from tests.conftest import World, assert_stats_match_recompute, stats_rows
from tests.helpers import set_access_until, sleep_row

START = "2026-10-01T10:00:00+00:00"
END = "2026-10-01T11:00:00+00:00"


def _base(world: World) -> str:
    return f"/api/babies/{world.baby_id}/sleep"


def _add_with_note(client: TestClient, world: World, note: str = "fussy") -> dict[str, Any]:
    body = {"start_at": START, "end_at": END, "notes": note, "fell_asleep_where": "crib"}
    r = client.post(_base(world), json=body, headers=world.mom)
    assert r.status_code == 201, r.text
    return r.json()  # type: ignore[no-any-return]


def _patch(client: TestClient, world: World, sid: str, body: dict[str, Any]) -> Any:
    return client.patch(f"{_base(world)}/{sid}", json=body, headers=world.mom)


# ---------- clearing ----------


def test_editing_a_sleep_with_an_emptied_note_clears_it(client: TestClient, world: World) -> None:
    """QA's repro from the issue: what the edit sheet sends for an emptied Notes field
    (``notes: f.notes.value.trim() || null``), with the times unchanged."""
    sid = _add_with_note(client, world)["id"]
    r = _patch(client, world, sid, {"start_at": START, "end_at": END, "notes": None})
    assert r.status_code == 200, r.text
    assert r.json()["notes"] is None
    # The log and the export show no note either.
    [row] = client.get(_base(world), headers=world.mom).json()
    assert row["notes"] is None
    export = client.get(f"{_base(world)}/export.csv", headers=world.mom)
    assert export.status_code == 200, export.text
    assert "fussy" not in export.text


@pytest.mark.parametrize("blank", ["", "   ", "\t \n"])
def test_an_empty_or_blank_note_is_stored_as_null(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session], blank: str
) -> None:
    """A hand-made request with ``""`` or only spaces clears too, and leaves null in the
    database, not an empty string (so the log, the export and the delete warning all see
    "no note")."""
    sid = _add_with_note(client, world)["id"]
    r = _patch(client, world, sid, {"notes": blank})
    assert r.status_code == 200, r.text
    assert r.json()["notes"] is None
    assert sleep_row(db_session_factory, sid).notes is None


def test_new_text_still_replaces_the_note(client: TestClient, world: World) -> None:
    sid = _add_with_note(client, world)["id"]
    r = _patch(client, world, sid, {"notes": "settled fast"})
    assert r.status_code == 200, r.text
    assert r.json()["notes"] == "settled fast"


# ---------- keeping ----------


@pytest.mark.parametrize(
    "body",
    [
        pytest.param({"fell_asleep_where": "car", "fell_asleep_how": None}, id="only tags"),
        pytest.param({"start_at": "2026-10-01T10:05:00+00:00"}, id="only start"),
        pytest.param({"end_at": "2026-10-01T11:10:00+00:00"}, id="only end"),
        pytest.param({}, id="nothing"),
    ],
)
def test_a_patch_without_notes_keeps_the_note(
    client: TestClient, world: World, body: dict[str, Any]
) -> None:
    """The where/how chips and "Fix start / wake-up time" send no ``notes``: the note stays."""
    sid = _add_with_note(client, world)["id"]
    r = _patch(client, world, sid, body)
    assert r.status_code == 200, r.text
    assert r.json()["notes"] == "fussy"


def test_a_stale_edit_without_notes_keeps_the_other_parents_note(
    client: TestClient, world: World
) -> None:
    """QA's round-1 finding: mom adds a sleep with no note and opens Edit; dad then adds a
    note; mom changes only the wake-up time and saves. The edit sheet leaves ``notes`` out
    when the field still shows its prefill, so dad's note stays (only an emptied field sends
    ``null``, which clears)."""
    body = {"start_at": START, "end_at": END}
    sid = client.post(_base(world), json=body, headers=world.mom).json()["id"]
    r = client.patch(f"{_base(world)}/{sid}", json={"notes": "dad: fever"}, headers=world.dad)
    assert r.status_code == 200, r.text
    # What mom's sheet sends now: the times and both tags, no ``notes``.
    stale = {
        "start_at": START,
        "end_at": "2026-10-01T11:15:00+00:00",
        "fell_asleep_where": None,
        "fell_asleep_how": None,
    }
    r = _patch(client, world, sid, stale)
    assert r.status_code == 200, r.text
    assert r.json()["notes"] == "dad: fever"
    assert r.json()["end_at"].startswith("2026-10-01T11:15")


def test_the_auto_stop_answer_keeps_the_note(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """``services/prompts.py`` answers "woke at" with ``update_session(..., None)``: None
    there still means "keep the note"."""
    sid = _add_with_note(client, world)["id"]
    with db_session_factory() as db:
        s = db.get(SleepSession, sleep_row(db_session_factory, sid).id)
        assert s is not None
        new_end = datetime(2026, 10, 1, 11, 20, tzinfo=UTC)
        update_session(db, s, None, new_end, None)
    assert sleep_row(db_session_factory, sid).notes == "fussy"


# ---------- no side effects ----------


def test_clearing_the_note_moves_no_time_and_no_stats_row(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """A note-only edit, as before: same times, same end reason, the stats rows untouched."""
    now = datetime.now(UTC)
    start, end = now - timedelta(hours=3), now - timedelta(hours=2)
    body = {"start_at": start.isoformat(), "end_at": end.isoformat(), "notes": "fussy"}
    added = client.post(_base(world), json=body, headers=world.mom).json()
    with db_session_factory() as db:
        before = stats_rows(db, world.baby_id)
    assert before, "the sleep made a stats row to compare with"

    r = _patch(client, world, added["id"], {**body, "notes": None})
    assert r.status_code == 200, r.text
    saved = r.json()
    for key in ("start_at", "end_at", "end_reason", "duration_minutes"):
        assert saved[key] == added[key], key
    with db_session_factory() as db:
        assert stats_rows(db, world.baby_id) == before
    assert_stats_match_recompute(db_session_factory, world.baby_id)


# ---------- access (unchanged) ----------


@pytest.mark.parametrize(
    ("who", "status"),
    [("consultant", 403), ("ended consultant", 404), ("stranger", 404)],
)
def test_only_parents_can_clear_a_note(
    client: TestClient,
    world: World,
    db_session_factory: sessionmaker[Session],
    who: str,
    status: int,
) -> None:
    """The same refusals as any edit: a consultant 403 "Parents only"; an ended consultant
    and an outsider 404, so they can't learn the baby exists. The note stays."""
    sid = _add_with_note(client, world)["id"]
    if who == "ended consultant":
        past = datetime.now(UTC) - timedelta(days=1)
        set_access_until(db_session_factory, world.consultant_member_id, past)
    headers = world.stranger if who == "stranger" else world.consultant
    r = client.patch(f"{_base(world)}/{sid}", json={"notes": None}, headers=headers)
    assert r.status_code == status, r.text
    assert sleep_row(db_session_factory, sid).notes == "fussy"
