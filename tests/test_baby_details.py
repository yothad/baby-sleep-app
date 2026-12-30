"""Baby details (#455 slice 1): sex, milk, feeding, solids and a free note, per baby.

The answers live on the ``babies`` row. Parents read and change them; an active
consultant reads them (a change is 403); an ended consultant and an outsider get 404, and
an ended consultant's ``/api/me`` entry carries none of them. A parent who adds a baby
through the new form may send them with the baby, and that counts as "answered" (the
marker ``details_saved_at``, which slice 2's pop-up reads) even with every answer blank.
"""

import logging
import re
import threading
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import sentry_sdk
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.orm import Session, sessionmaker

from baby_sleep import tuning
from baby_sleep.db import make_engine
from baby_sleep.models import Baby, BabyMember
from baby_sleep.schemas import BabyDetailsIn
from baby_sleep.services import baby_details
from baby_sleep.services.private_events import carries_private_text, drop_private_text
from tests.conftest import World
from tests.helpers import static_text

NOT_ANSWERED: dict[str, Any] = {
    "sex": None,
    "milk": None,
    "feeding": None,
    "solids": None,
    "note": None,
}
ANSWERS: dict[str, Any] = {
    "sex": "girl",
    "milk": "both",  # breast milk and formula
    "feeding": "bottle",
    "solids": True,
    "note": "Sleeps with white noise.\nStarted daycare.",
}
# A text that must never reach a log line, a 422 answer or a Sentry event.
PRIVATE = "PRIVATE-NOTE-7f3a white noise"


def _url(world: World, baby_id: str | None = None) -> str:
    return f"/api/babies/{baby_id or world.baby_id}/details"


def _end_consultant(factory: sessionmaker[Session], world: World) -> None:
    with factory() as db:
        m = db.get(BabyMember, uuid.UUID(world.consultant_member_id))
        assert m is not None
        m.access_until = datetime.now(UTC) - timedelta(minutes=1)
        db.commit()


def _baby(factory: sessionmaker[Session], baby_id: str) -> Baby:
    with factory() as db:
        baby = db.get(Baby, uuid.UUID(baby_id))
        assert baby is not None
        return baby


# ---------- reading and changing, per role ----------


def test_a_baby_from_before_has_nothing_answered(client: TestClient, world: World) -> None:
    r = client.get(_url(world), headers=world.mom)
    assert r.status_code == 200, r.text
    assert r.json() == {**NOT_ANSWERED, "saved_at": None}


def test_a_parent_saves_and_the_other_parent_reads(client: TestClient, world: World) -> None:
    r = client.put(_url(world), headers=world.mom, json=ANSWERS)
    assert r.status_code == 200, r.text
    saved = r.json()
    assert {k: saved[k] for k in ANSWERS} == ANSWERS
    assert saved["saved_at"] is not None
    other = client.get(_url(world), headers=world.dad).json()
    assert other == saved


def test_each_answer_can_be_cleared_again(client: TestClient, world: World) -> None:
    assert client.put(_url(world), headers=world.mom, json=ANSWERS).status_code == 200
    r = client.put(_url(world), headers=world.dad, json=NOT_ANSWERED)
    assert r.status_code == 200, r.text
    body = r.json()
    assert {k: body[k] for k in NOT_ANSWERED} == NOT_ANSWERED
    assert body["saved_at"] is not None  # saved, even with every answer blank


def test_solids_no_is_kept_apart_from_not_answered(client: TestClient, world: World) -> None:
    r = client.put(_url(world), headers=world.mom, json={**NOT_ANSWERED, "solids": False})
    assert r.json()["solids"] is False
    assert client.get(_url(world), headers=world.dad).json()["solids"] is False


def test_milk_and_feeding_are_two_separate_answers(client: TestClient, world: World) -> None:
    """What milk (breast milk / formula / both) and how it is given (breast / bottle / both)
    are two questions (Yotam, 24 Dec on #466): every pair is kept as sent."""
    for milk in ("breast_milk", "formula", "both"):
        for feeding in ("breast", "bottle", "both"):
            body = {**NOT_ANSWERED, "milk": milk, "feeding": feeding}
            r = client.put(_url(world), headers=world.mom, json=body)
            assert r.status_code == 200, r.text
            got = client.get(_url(world), headers=world.dad).json()
            assert (got["milk"], got["feeding"]) == (milk, feeding)


def test_an_active_consultant_reads_but_cannot_change(client: TestClient, world: World) -> None:
    client.put(_url(world), headers=world.mom, json=ANSWERS)
    r = client.get(_url(world), headers=world.consultant)
    assert r.status_code == 200
    assert r.json()["milk"] == "both"
    r = client.put(_url(world), headers=world.consultant, json=NOT_ANSWERED)
    assert r.status_code == 403
    assert r.json()["detail"] == "Parents only"
    assert client.get(_url(world), headers=world.mom).json()["milk"] == "both"  # unchanged


def test_an_ended_consultant_gets_404(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    client.put(_url(world), headers=world.mom, json=ANSWERS)
    _end_consultant(db_session_factory, world)
    assert client.get(_url(world), headers=world.consultant).status_code == 404
    r = client.put(_url(world), headers=world.consultant, json=NOT_ANSWERED)
    assert r.status_code == 404
    assert r.json()["detail"] == "Baby not found"


def test_an_ended_consultants_me_entry_has_no_answers(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    client.put(_url(world), headers=world.mom, json={**ANSWERS, "note": PRIVATE})
    _end_consultant(db_session_factory, world)
    me = client.get("/api/me", headers=world.consultant)
    assert me.status_code == 200
    (entry,) = me.json()["babies"]
    assert entry["has_access"] is False
    # ``sex`` is on every /api/me entry, for the Hebrew wording (#549); here it is null.
    assert entry["sex"] is None
    assert not {"milk", "feeding", "solids", "note", "details"} & entry.keys()
    assert PRIVATE not in me.text and "girl" not in me.text


def test_me_carries_the_sex_for_the_hebrew_wording(client: TestClient, world: World) -> None:
    """Each /api/me entry says the baby's sex, so the app words Hebrew texts about the baby
    as a girl or a boy (#549): parents and an active consultant see it, null when unanswered.
    """
    (entry,) = client.get("/api/me", headers=world.mom).json()["babies"]
    assert entry["sex"] is None
    client.put(_url(world), headers=world.mom, json={**ANSWERS, "sex": "boy"})
    for who in (world.mom, world.dad, world.consultant):
        (entry,) = client.get("/api/me", headers=who).json()["babies"]
        assert entry["sex"] == "boy"


def test_an_outsider_gets_404(client: TestClient, world: World) -> None:
    assert client.get(_url(world), headers=world.stranger).status_code == 404
    r = client.put(_url(world), headers=world.stranger, json=ANSWERS)
    assert r.status_code == 404
    assert client.get(_url(world), headers=world.mom).json()["sex"] is None
    assert client.get(_url(world, str(uuid.uuid4())), headers=world.mom).status_code == 404


def test_signed_out_gets_401(client: TestClient, world: World) -> None:
    assert client.get(_url(world)).status_code == 401
    assert client.put(_url(world), json=ANSWERS).status_code == 401


# ---------- validation ----------


@pytest.mark.parametrize(
    "change",
    [
        {"sex": "other"},
        {"sex": "Girl"},
        {"milk": "breast"},  # a feeding answer, not a milk one
        {"milk": "cow"},
        {"feeding": "formula"},  # a milk answer, not a feeding one
        {"feeding": "breast_milk"},
        {"solids": "maybe"},
        {"note": "x" * (tuning.BABY_DETAILS_NOTE_MAX + 1)},
        {"note": "a\0b"},
        {"solids": "yes"},
        {"solids": 1},
        {"extra": 1},
    ],
    ids=[
        "sex",
        "sex-case",
        "milk-breast",
        "milk-cow",
        "feeding-formula",
        "feeding-breast_milk",
        "solids",
        "note-long",
        "note-nul",
        "solids-yes",
        "solids-1",
        "extra",
    ],
)
def test_bad_values_are_422(client: TestClient, world: World, change: dict[str, Any]) -> None:
    r = client.put(_url(world), headers=world.mom, json={**ANSWERS, **change})
    assert r.status_code == 422, r.text
    assert client.get(_url(world), headers=world.mom).json()["saved_at"] is None


def test_a_lone_surrogate_in_the_note_is_422(client: TestClient, world: World) -> None:
    """Sent as raw bytes: httpx can't encode the character itself (#145)."""
    r = client.put(
        _url(world),
        content=(
            b'{"sex": null, "milk": null, "feeding": null, "solids": null, "note": "a\\ud800b"}'
        ),
        headers={**world.mom, "Content-Type": "application/json"},
    )
    assert r.status_code == 422, r.text


def test_every_field_must_be_sent(client: TestClient, world: World) -> None:
    """The form always sends every answer; a missing one is a mistake, not "clear it"."""
    r = client.put(_url(world), headers=world.mom, json={"sex": "boy"})
    assert r.status_code == 422


def test_the_note_is_trimmed_and_blank_is_not_answered(client: TestClient, world: World) -> None:
    limit = tuning.BABY_DETAILS_NOTE_MAX
    # 500 characters after trimming is fine, however many spaces are around them.
    r = client.put(_url(world), headers=world.mom, json={**ANSWERS, "note": f"  {'x' * limit}\n "})
    assert r.status_code == 200, r.text
    assert r.json()["note"] == "x" * limit
    r = client.put(_url(world), headers=world.mom, json={**ANSWERS, "note": "  \n\t "})
    assert r.json()["note"] is None
    r = client.put(_url(world), headers=world.mom, json={**ANSWERS, "note": " two\nlines "})
    assert r.json()["note"] == "two\nlines"  # line breaks inside are kept


def test_the_app_note_limit_is_the_servers() -> None:
    """The phone's maxlength (BABY_DETAILS_NOTE_MAX in app.js) copies tuning's value; changing
    only one of them would let the app send notes the server refuses, or cut them too short."""
    found = re.search(r"const BABY_DETAILS_NOTE_MAX = (\d+);", static_text("app.js"))
    assert found and int(found.group(1)) == tuning.BABY_DETAILS_NOTE_MAX


def test_a_422_does_not_echo_the_note(client: TestClient, world: World) -> None:
    r = client.put(_url(world), headers=world.mom, json={**ANSWERS, "note": PRIVATE * 100})
    assert r.status_code == 422
    assert PRIVATE not in r.text


# ---------- adding a baby ----------


def test_a_parent_adds_a_baby_with_the_answers(client: TestClient, signup: Any) -> None:
    mom = signup("mom@x.com")
    r = client.post("/api/babies", headers=mom, json={"name": "Noa", "details": ANSWERS})
    assert r.status_code == 201, r.text
    baby_id = r.json()["id"]
    # Only the sex comes back with the baby, so Today is worded right at once (#549).
    assert r.json()["sex"] == "girl"
    assert not {"milk", "feeding", "solids", "note", "details"} & r.json().keys()
    details = client.get(f"/api/babies/{baby_id}/details", headers=mom).json()
    assert {k: details[k] for k in ANSWERS} == ANSWERS
    assert details["saved_at"] is not None


def test_a_baby_added_with_every_answer_blank_counts_as_answered(
    client: TestClient, signup: Any
) -> None:
    mom = signup("mom@x.com")
    r = client.post("/api/babies", headers=mom, json={"name": "Noa", "details": NOT_ANSWERED})
    assert r.status_code == 201, r.text
    details = client.get(f"/api/babies/{r.json()['id']}/details", headers=mom).json()
    assert details == {**NOT_ANSWERED, "saved_at": details["saved_at"]}
    assert details["saved_at"] is not None


def test_a_baby_added_without_details_is_not_answered(client: TestClient, signup: Any) -> None:
    """An older app version (or the CLI) sends no details: the baby works, nothing is saved,
    and slice 2's pop-up will ask."""
    mom = signup("mom@x.com")
    r = client.post("/api/babies", headers=mom, json={"name": "Noa"})
    assert r.status_code == 201, r.text
    baby_id = r.json()["id"]
    assert client.get(f"/api/babies/{baby_id}/details", headers=mom).json() == {
        **NOT_ANSWERED,
        "saved_at": None,
    }
    assert client.post(f"/api/babies/{baby_id}/sleep/start", headers=mom).status_code == 201


def test_bad_details_on_a_new_baby_save_nothing(client: TestClient, signup: Any) -> None:
    mom = signup("mom@x.com")
    r = client.post(
        "/api/babies", headers=mom, json={"name": "Noa", "details": {**ANSWERS, "milk": "cow"}}
    )
    assert r.status_code == 422
    assert client.get("/api/me", headers=mom).json()["babies"] == []


def test_a_consultant_cannot_set_the_answers_when_adding_a_family(
    client: TestClient, signup: Any
) -> None:
    cons = signup("c@x.com", account_type="consultant")
    until = (datetime.now(UTC) + timedelta(days=30)).isoformat()
    body = {"name": "Noa", "access_until": until}
    r = client.post("/api/babies", headers=cons, json={**body, "details": ANSWERS})
    assert r.status_code == 403
    assert r.json()["detail"] == "Parents only"
    assert client.get("/api/me", headers=cons).json()["babies"] == []
    # Without details the family is created as before, with nothing answered.
    r = client.post("/api/babies", headers=cons, json=body)
    assert r.status_code == 201, r.text
    details = client.get(f"/api/babies/{r.json()['id']}/details", headers=cons).json()
    assert details == {**NOT_ANSWERED, "saved_at": None}


# ---------- two parents at once ----------


def test_two_parents_saving_at_once_last_save_wins(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """Both saves answer 200 and the row holds one of the two whole sets, never a mix."""
    first = {**ANSWERS, "sex": "girl", "note": "from mom"}
    second = {
        **NOT_ANSWERED,
        "sex": "boy",
        "milk": "formula",
        "feeding": "breast",
        "note": "from dad",
    }
    answers: list[int] = []
    start = threading.Barrier(2)

    def save(headers: dict[str, str], body: dict[str, Any]) -> None:
        start.wait()
        answers.append(client.put(_url(world), headers=headers, json=body).status_code)

    threads = [
        threading.Thread(target=save, args=(world.mom, first)),
        threading.Thread(target=save, args=(world.dad, second)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert answers == [200, 200]
    got = client.get(_url(world), headers=world.mom).json()
    assert {k: got[k] for k in first} in (first, second)


def test_a_save_writes_every_answer_even_the_unchanged_ones(
    world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """The race above, step by step: dad's screen loaded the row before mom saved. His save
    must write every answer, also those equal to what he loaded (solids still not answered),
    or mom's solids would stay next to dad's other answers: a mix of the two."""
    baby_id = uuid.UUID(world.baby_id)
    with db_session_factory() as dad_db:
        dads_baby = dad_db.get(Baby, baby_id)  # loaded before mom saves
        assert dads_baby is not None
        with db_session_factory() as mom_db:
            moms_baby = mom_db.get(Baby, baby_id)
            assert moms_baby is not None
            baby_details.BabyDetailsService(mom_db).save(moms_baby, BabyDetailsIn(**ANSWERS))
        dads = {
            **NOT_ANSWERED,
            "sex": "boy",
            "milk": "formula",
            "feeding": "breast",
            "note": "from dad",
        }
        baby_details.BabyDetailsService(dad_db).save(dads_baby, BabyDetailsIn(**dads))
    saved = _baby(db_session_factory, world.baby_id)
    assert (saved.sex, saved.milk, saved.feeding, saved.solids, saved.details_note) == (
        "boy",
        "formula",
        "breast",
        None,
        "from dad",
    )


# ---------- the note stays out of logs and Sentry ----------


def test_the_note_is_not_in_the_server_log(
    client: TestClient, world: World, signup: Any, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    client.put(_url(world), headers=world.mom, json={**ANSWERS, "note": PRIVATE})
    client.put(_url(world), headers=world.mom, json={**ANSWERS, "note": PRIVATE * 100})  # 422
    client.post("/api/babies", headers=world.mom, json={"name": "B", "details": {**ANSWERS}})
    client.get(_url(world), headers=world.mom)
    assert caplog.records  # the requests were logged
    assert PRIVATE not in caplog.text


def test_the_note_is_not_in_a_sentry_event(
    sentry: Any, client: TestClient, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An error while saving becomes a Sentry event with the request and the stack frames'
    local variables; none may hold the note (Sentry sends a JSON body even without PII)."""

    def broken(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("database hiccup")

    monkeypatch.setattr(baby_details.BabyDetailsService, "apply", broken)
    nested = {**ANSWERS, "note": PRIVATE}
    app: FastAPI = client.app  # type: ignore[assignment]
    with TestClient(app, raise_server_exceptions=False) as c:
        assert c.put(_url(world), headers=world.mom, json=nested).status_code == 500
        r = c.post("/api/babies", headers=world.mom, json={"name": "B", "details": nested})
        assert r.status_code == 500
    sentry_sdk.flush()
    text = sentry.text()
    assert text.count("database hiccup") >= 2  # both events were sent
    assert "PRIVATE-NOTE" not in text


def test_the_engine_hides_statement_parameters() -> None:
    """SQLAlchemy writes a failed statement's parameters into the error message, which
    Sentry and the server log keep; the engine must leave them out."""
    assert make_engine("sqlite://").hide_parameters


def test_a_database_error_does_not_carry_the_note(
    sentry: Any,
    client: TestClient,
    world: World,
    db_session_factory: sessionmaker[Session],
) -> None:
    """Given a parent saving the note PRIVATE, when the database refuses the UPDATE of
    ``babies`` with a real driver error, then the answer is 500, a Sentry event is sent, and
    PRIVATE is in neither that event nor the text of the error that was raised."""
    engine = db_session_factory.kw["bind"]
    raised: list[BaseException] = []

    def refuse_update(conn: Any, cursor: Any, statement: str, *args: Any) -> None:
        if statement.lstrip().upper().startswith("UPDATE BABIES"):
            # The driver's own error class, so SQLAlchemy wraps it as it would a real one.
            raise engine.dialect.loaded_dbapi.OperationalError("connection dropped")

    def keep_error(context: Any) -> None:
        raised.append(context.sqlalchemy_exception)

    event.listen(engine, "before_cursor_execute", refuse_update)
    event.listen(engine, "handle_error", keep_error)
    app: FastAPI = client.app  # type: ignore[assignment]
    try:
        with TestClient(app, raise_server_exceptions=False) as c:
            answer = c.put(_url(world), headers=world.mom, json={**ANSWERS, "note": PRIVATE})
    finally:
        event.remove(engine, "before_cursor_execute", refuse_update)
        event.remove(engine, "handle_error", keep_error)
    assert answer.status_code == 500
    assert raised  # the database error really happened
    assert all("PRIVATE-NOTE" not in str(e) for e in raised)
    sentry_sdk.flush()
    text = sentry.text()
    assert "OperationalError" in text  # the event was sent
    assert "PRIVATE-NOTE" not in text


@pytest.mark.parametrize(
    ("url", "private"),
    [
        ("https://app.test/api/babies", True),
        ("https://app.test/api/babies/", True),
        ("https://app.test/api/babies/0b1e/details", True),
        ("/api/babies/0b1e/details", True),
        ("https://app.test/api/babies/0b1e/members", False),
        ("https://app.test/api/babies/0b1e/sleep", False),
        ("https://app.test/api/me", False),
    ],
)
def test_which_requests_may_carry_the_note(url: str, private: bool) -> None:
    assert carries_private_text(url) is private


def test_drop_private_text_keeps_what_finds_the_error() -> None:
    frame = {"filename": "babies.py", "function": "save_details", "lineno": 9, "vars": {"b": 1}}
    event: dict[str, Any] = {
        "request": {"url": "https://app.test/api/babies/1/details", "data": {"note": PRIVATE}},
        "exception": {"values": [{"type": "RuntimeError", "stacktrace": {"frames": [frame]}}]},
    }
    out = drop_private_text(event)
    assert "data" not in out["request"] and out["request"]["url"].endswith("/details")
    [kept] = out["exception"]["values"][0]["stacktrace"]["frames"]
    assert kept == {"filename": "babies.py", "function": "save_details", "lineno": 9}
    other = {"request": {"url": "https://app.test/api/me", "data": {"x": 1}}}
    assert drop_private_text(other) == {
        "request": {"url": "https://app.test/api/me", "data": {"x": 1}}
    }


# ---------- deleted with the baby ----------


def test_the_answers_live_on_the_baby_row(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """No second table holds them, so they go when the baby's row goes (#280 later)."""
    client.put(_url(world), headers=world.mom, json={**ANSWERS, "note": PRIVATE})
    baby = _baby(db_session_factory, world.baby_id)
    assert (baby.sex, baby.milk, baby.feeding, baby.solids, baby.details_note) == (
        "girl",
        "both",
        "bottle",
        True,
        PRIVATE,
    )
    with db_session_factory() as db:
        db.delete(db.get(Baby, uuid.UUID(world.baby_id)))
        db.commit()
        tables = [t for t in Baby.metadata.sorted_tables]
        for t in tables:
            if t.name == "babies":
                continue
            for col in t.columns:
                assert col.name not in {"sex", "milk", "feeding", "solids", "details_note"}, t.name
