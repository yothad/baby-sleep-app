"""A baby's name can't hold a line break or another control character (#246), and must hold
at least one visible character (#442, a 422 of type ``blank_name``).

``POST /api/babies`` (a parent's "Add a baby", a consultant's "Add family") refuses such a
name with a 422 of type ``control_character``, a fixed code the app translates
(``addBaby.err.controlChar``). Quotes, ``;``, ``/`` and the invisible marks inside real
text (an RTL mark in a Hebrew name) stay allowed. Other text fields keep today's rule
(``schemas.Text``: only NUL and lone surrogates are refused). Synthetic babies only.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from baby_sleep.models import Baby
from baby_sleep.schemas import BabyCreate
from tests.conftest import World

# One of each kind the spec names: C0 controls (LF, CR, tab), a C1 control (NEL) and the
# Unicode line / paragraph separators, which also break a line.
REFUSED = {
    "line feed": "Bo\nby",
    "carriage return": "Bo\rby",
    "tab": "Bo\tby",
    "next line U+0085": "Bo\u0085by",
    "line separator U+2028": "Bo\u2028by",
    "paragraph separator U+2029": "Bo\u2029by",
    "delete U+007F": "Bo\u007fby",
}
ACCEPTED = {
    "quotes, slash, semicolon": 'O\'Neil "Bo" / נועה;',
    "RTL mark in a Hebrew name": "נועה\u200f",
    "emoji with a joiner": "Bo \U0001f469\u200d\U0001f467",
}


def _count_babies(factory: sessionmaker[Session]) -> int:
    with factory() as db:
        return db.scalar(select(func.count()).select_from(Baby)) or 0


@pytest.mark.parametrize("name", REFUSED.values(), ids=REFUSED.keys())
def test_a_name_with_a_control_character_is_refused(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session], name: str
) -> None:
    before = _count_babies(db_session_factory)
    r = client.post("/api/babies", headers=world.mom, json={"name": name})
    assert r.status_code == 422, r.text
    [problem] = r.json()["detail"]
    assert problem["type"] == "control_character"
    assert problem["loc"] == ["body", "name"]
    assert "input" not in problem
    # Nothing saved.
    assert _count_babies(db_session_factory) == before


def test_a_consultant_adding_a_family_is_refused_too(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """The "Add family" form sends the same request with an access end date."""
    before = _count_babies(db_session_factory)
    until = (datetime.now(UTC) + timedelta(days=30)).isoformat()
    r = client.post(
        "/api/babies",
        headers=world.consultant,
        json={"name": "Bo\nby", "access_until": until},
    )
    assert r.status_code == 422, r.text
    assert [p["type"] for p in r.json()["detail"]] == ["control_character"]
    assert _count_babies(db_session_factory) == before


@pytest.mark.parametrize("name", ACCEPTED.values(), ids=ACCEPTED.keys())
def test_ordinary_characters_in_a_name_are_kept(
    client: TestClient, world: World, name: str
) -> None:
    r = client.post("/api/babies", headers=world.mom, json={"name": name})
    assert r.status_code == 201, r.text
    assert r.json()["name"] == name


@pytest.mark.parametrize("name", ["a\0b", "a\ud800b"])
def test_nul_and_lone_surrogate_keep_their_own_message(name: str) -> None:
    """``check_text`` still runs first, so these keep the #144 / #145 refusal."""
    with pytest.raises(ValidationError) as caught:
        BabyCreate(name=name)
    assert caught.value.errors()[0]["type"] != "control_character"


def test_check_baby_name_returns_a_good_name_unchanged() -> None:
    # Imported here, so the API tests above fail on their asserts without the change.
    from baby_sleep.schemas import check_baby_name

    assert check_baby_name("Noa Levi") == "Noa Levi"


def test_other_text_fields_keep_todays_rule(client: TestClient, world: World) -> None:
    """A line break in a sleep's notes is still saved: the rule is only for names."""
    start = datetime.now(UTC) - timedelta(days=1)
    r = client.post(
        f"/api/babies/{world.baby_id}/sleep",
        headers=world.mom,
        json={
            "start_at": start.isoformat(),
            "end_at": (start + timedelta(hours=1)).isoformat(),
            "notes": "line one\nline two\tend",
        },
    )
    assert r.status_code == 201, r.text
    assert r.json()["notes"] == "line one\nline two\tend"


def test_a_name_already_saved_with_a_line_break_still_lists(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """Babies saved before the rule aren't changed, and the API still answers for them."""
    with db_session_factory() as db:
        baby = db.get(Baby, uuid.UUID(world.baby_id))
        assert baby is not None
        baby.name = "Old\nName"
        db.commit()
    r = client.get("/api/me", headers=world.mom)
    assert r.status_code == 200, r.text
    assert "Old\nName" in [b["name"] for b in r.json()["babies"]]


# ---------- a name with nothing visible (#442) ----------

# Empty, spaces, a no-break space, a zero-width space, and a mix of invisible marks: nothing
# on screen, so no name. Tab and newline alone are blank too (nothing visible), not a control
# character: the person typed no name at all.
BLANK = {
    "empty": "",
    "three spaces": "   ",
    "no-break space U+00A0": "\u00a0",
    "zero-width space U+200B": "\u200b",
    "zero-width space, space, RTL mark": "\u200b \u200f",
    "tab and newline only": "\t\n",
}


@pytest.mark.parametrize("name", BLANK.values(), ids=BLANK.keys())
def test_a_parent_cannot_add_a_baby_without_a_visible_name(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session], name: str
) -> None:
    before = _count_babies(db_session_factory)
    r = client.post("/api/babies", headers=world.mom, json={"name": name, "timezone": "UTC"})
    assert r.status_code == 422, r.text
    [problem] = r.json()["detail"]
    assert problem["type"] == "blank_name"
    assert problem["loc"] == ["body", "name"]
    assert _count_babies(db_session_factory) == before


@pytest.mark.parametrize("name", BLANK.values(), ids=BLANK.keys())
def test_a_consultant_cannot_add_a_family_without_a_visible_name(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session], name: str
) -> None:
    before = _count_babies(db_session_factory)
    until = (datetime.now(UTC) + timedelta(days=30)).isoformat()
    r = client.post(
        "/api/babies", headers=world.consultant, json={"name": name, "access_until": until}
    )
    assert r.status_code == 422, r.text
    assert [p["type"] for p in r.json()["detail"]] == ["blank_name"]
    assert _count_babies(db_session_factory) == before


def test_spaces_around_a_name_are_trimmed(client: TestClient, world: World) -> None:
    r = client.post("/api/babies", headers=world.mom, json={"name": "  Noa  "})
    assert r.status_code == 201, r.text
    assert r.json()["name"] == "Noa"


@pytest.mark.parametrize("name", ["\u200bNoa", "Noa\u200f", " \u00a0Noa\u200b "])
def test_invisible_marks_next_to_a_real_name_are_allowed(
    client: TestClient, world: World, name: str
) -> None:
    r = client.post("/api/babies", headers=world.mom, json={"name": name})
    assert r.status_code == 201, r.text


@pytest.mark.parametrize("name", ["Noa\n", "\tNoa", " Bo\nby "])
def test_a_visible_name_with_a_control_character_keeps_its_own_refusal(
    client: TestClient, world: World, name: str
) -> None:
    """Something visible plus a line break or tab: ``control_character``, not blank."""
    r = client.post("/api/babies", headers=world.mom, json={"name": name})
    assert r.status_code == 422, r.text
    assert [p["type"] for p in r.json()["detail"]] == ["control_character"]


def test_the_length_limit_is_unchanged(client: TestClient, world: World) -> None:
    ok = client.post("/api/babies", headers=world.mom, json={"name": "N" * 100})
    assert ok.status_code == 201, ok.text
    long = client.post("/api/babies", headers=world.mom, json={"name": "N" * 101})
    assert long.status_code == 422, long.text
    assert [p["type"] for p in long.json()["detail"]] == ["string_too_long"]


def test_nul_only_keeps_its_own_message() -> None:
    """``check_text`` still runs first, so a name of only NUL keeps the #144 refusal."""
    with pytest.raises(ValidationError) as caught:
        BabyCreate(name="\0")
    assert caught.value.errors()[0]["type"] != "blank_name"


def test_a_baby_saved_earlier_with_a_blank_name_still_lists(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """Names saved before the rule aren't changed, and /api/me still answers for them."""
    with db_session_factory() as db:
        baby = db.get(Baby, uuid.UUID(world.baby_id))
        assert baby is not None
        baby.name = "\u200b"
        db.commit()
    r = client.get("/api/me", headers=world.mom)
    assert r.status_code == 200, r.text
    assert "\u200b" in [b["name"] for b in r.json()["babies"]]
