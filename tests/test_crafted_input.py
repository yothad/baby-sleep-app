"""Hand-made requests get a 422, never a 500 (#156, #145, #144).

The app's own screens can't send any of these; only a crafted request can. Each one used to
crash the server (500) instead of being refused like any other bad input:

* **#156** a sleep time from year 1: the sleep-day maths overflowed Python's dates. Sleep
  times must now be in ``tuning.EARLIEST_SLEEP_YEAR`` (2000) or later.
* **#145** a lone UTF-16 surrogate (``\\ud800``) in a JSON string: Pydantic refused it, but
  FastAPI's 422 copied it back as ``input`` and the response couldn't be encoded. The app's
  422 handler leaves ``input`` out and writes non-ASCII as ``\\uXXXX`` escapes.
* **#144** a NUL character inside text: Postgres can't store it (500), SQLite saved it. Every
  free-text field now refuses it (``schemas.Text`` / ``schemas.check_text``).

Synthetic babies only.
"""

import inspect
import re
import typing
from datetime import datetime, timedelta
from typing import Any

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from pydantic import BaseModel, TypeAdapter, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from baby_sleep.main import API_ROUTERS
from baby_sleep.models import Baby, ChatMessage, Comment, SleepSession
from baby_sleep.schemas import HAS_NUL, TOO_EARLY
from tests.conftest import World

YEAR_ONE = {"start_at": "0001-01-01T03:30:00+02:00", "end_at": "0001-01-01T04:30:00+02:00"}
# Before year 1 once converted to UTC: overflowed even before the stats step.
BEFORE_YEAR_ONE_IN_UTC = {
    "start_at": "0001-01-01T00:30:00+02:00",
    "end_at": "0001-01-01T01:30:00+02:00",
}


def _sleeps(world: World) -> str:
    return f"/api/babies/{world.baby_id}/sleep"


def _count(factory: sessionmaker[Session], model: type[Any]) -> int:
    with factory() as db:
        return db.scalar(select(func.count()).select_from(model)) or 0


def _messages(r: Any) -> list[str]:
    return [e["msg"] for e in r.json()["detail"]]


# ---------- #156: sleep times before 2000 ----------


@pytest.mark.parametrize("times", [YEAR_ONE, BEFORE_YEAR_ONE_IN_UTC])
def test_year_one_is_422_not_500(client: TestClient, world: World, times: dict[str, str]) -> None:
    r = client.post(_sleeps(world), headers=world.mom, json=times)
    assert r.status_code == 422, r.text
    assert any(TOO_EARLY in m for m in _messages(r))
    # A stable code the app translates (when.err.tooEarly in en.json and he.json).
    too_early = [e for e in r.json()["detail"] if e["type"] == "too_early"]
    assert [e["loc"] for e in too_early] == [["body", "start_at"], ["body", "end_at"]]
    assert too_early[0]["ctx"] == {"year": 2000}


def test_a_bulk_row_past_year_9999_in_utc_says_out_of_range(
    client: TestClient, world: World
) -> None:
    """It has an offset, so it isn't reported as "must include a timezone offset" (QA on #233)."""
    rows = [{"start_at": "9999-12-31T22:00:00-05:00", "end_at": "9999-12-31T23:00:00-05:00"}]
    r = client.post(f"{_sleeps(world)}/bulk", headers=world.mom, json={"rows": rows})
    assert r.status_code == 422, r.text
    messages = _messages(r)
    assert messages and all("out of range" in m for m in messages)
    assert ["body", "rows", 0, "start_at"] in [e["loc"] for e in r.json()["detail"]]


@pytest.mark.parametrize("times", [YEAR_ONE, BEFORE_YEAR_ONE_IN_UTC])
def test_year_one_in_bulk_is_422_on_its_row(
    client: TestClient,
    world: World,
    db_session_factory: sessionmaker[Session],
    times: dict[str, str],
) -> None:
    good = datetime.now().astimezone() - timedelta(days=2)
    rows = [
        {"start_at": good.isoformat(), "end_at": (good + timedelta(hours=1)).isoformat()},
        times,
    ]
    r = client.post(f"{_sleeps(world)}/bulk", headers=world.mom, json={"rows": rows})
    assert r.status_code == 422, r.text
    # On the row it belongs to, so the "Add several" screen shows it next to that row.
    locs = [e["loc"] for e in r.json()["detail"]]
    assert ["body", "rows", 1, "start_at"] in locs
    assert _count(db_session_factory, SleepSession) == 0


def test_a_naive_year_one_time_in_bulk_is_422(client: TestClient, world: World) -> None:
    rows = [{"start_at": "0001-01-01T03:30:00", "end_at": "0001-01-01T04:30:00"}]
    r = client.post(f"{_sleeps(world)}/bulk", headers=world.mom, json={"rows": rows})
    assert r.status_code == 422, r.text


def test_the_year_before_the_limit_is_refused_with_a_clear_message(
    client: TestClient, world: World
) -> None:
    times = {"start_at": "1999-12-31T21:00:00+02:00", "end_at": "1999-12-31T22:00:00+02:00"}
    r = client.post(_sleeps(world), headers=world.mom, json=times)
    assert r.status_code == 422, r.text
    assert any("year 2000 or later" in m for m in _messages(r))


def test_a_sleep_in_the_first_year_allowed_is_accepted(client: TestClient, world: World) -> None:
    times = {"start_at": "2000-01-01T21:00:00+02:00", "end_at": "2000-01-01T22:00:00+02:00"}
    r = client.post(_sleeps(world), headers=world.mom, json=times)
    assert r.status_code == 201, r.text


def test_editing_or_starting_in_year_one_is_422(client: TestClient, world: World) -> None:
    start = datetime.now().astimezone() - timedelta(days=1)
    made = client.post(
        _sleeps(world),
        headers=world.mom,
        json={"start_at": start.isoformat(), "end_at": (start + timedelta(hours=1)).isoformat()},
    )
    assert made.status_code == 201, made.text
    edit = client.patch(
        f"{_sleeps(world)}/{made.json()['id']}",
        headers=world.mom,
        json={"start_at": BEFORE_YEAR_ONE_IN_UTC["start_at"]},
    )
    assert edit.status_code == 422, edit.text
    started = client.post(
        f"{_sleeps(world)}/start", headers=world.mom, json={"at": YEAR_ONE["start_at"]}
    )
    assert started.status_code == 422, started.text


def test_any_offset_time_that_overflows_utc_is_422(client: TestClient, world: World) -> None:
    """``require_tz`` is shared by every time with an offset: an overflow there is a 422 too."""
    r = client.get(f"{_sleeps(world)}?since=0001-01-01T00:30:00%2B02:00", headers=world.mom)
    assert r.status_code == 422, r.text


# ---------- #145: lone surrogates ----------


def test_lone_surrogate_gives_422_not_500(client: TestClient, world: World, chat: Any) -> None:
    fake = chat("Fake answer [1].")
    r = client.post(
        f"/api/babies/{world.baby_id}/chat",
        content=b'{"message": "hi \\ud800"}',
        headers={**world.mom, "Content-Type": "application/json"},
    )
    assert r.status_code == 422, r.text
    assert fake.calls == []


def test_lone_surrogate_in_baby_name_gives_422(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    before = _count(db_session_factory, Baby)
    r = client.post(
        "/api/babies",
        content=b'{"name": "a\\udc00b", "timezone": "Asia/Jerusalem"}',
        headers={**world.mom, "Content-Type": "application/json"},
    )
    assert r.status_code == 422, r.text
    assert _count(db_session_factory, Baby) == before


def test_422_keeps_its_usual_shape_without_echoing_the_input(
    client: TestClient, world: World
) -> None:
    """The app reads ``detail[].loc`` / ``msg`` / ``ctx`` (app.js); ``input`` is left out.

    A name one character too long: a problem with a ``ctx``. (An empty name used to be the
    example; since #442 it is ``blank_name``, which has no ``ctx``.)"""
    r = client.post("/api/babies", headers=world.mom, json={"name": "N" * 101, "secret": "x"})
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert detail and all({"type", "loc", "msg"} <= e.keys() for e in detail)
    assert all("input" not in e for e in detail)
    assert detail[0]["loc"] == ["body", "name"]
    assert detail[0]["ctx"] == {"max_length": 100}


def test_422_with_hebrew_reads_back_the_same(client: TestClient, world: World) -> None:
    """Non-ASCII in a message is escaped (``\\uXXXX``), which JSON reads back unchanged."""
    r = client.post("/api/babies", headers=world.mom, json={"name": "גילי", "timezone": "שעון/לא"})
    assert r.status_code == 422, r.text
    assert r.content.isascii()
    assert "שעון/לא" in r.json()["detail"][0]["msg"]


# ---------- #144: NUL inside text ----------


def test_nul_inside_question_is_refused(
    client: TestClient, world: World, chat: Any, db_session_factory: sessionmaker[Session]
) -> None:
    fake = chat("Fake answer [1].")
    r = client.post(
        f"/api/babies/{world.baby_id}/chat",
        content=b'{"message": "hi\\u0000there"}',
        headers={**world.mom, "Content-Type": "application/json"},
    )
    assert r.status_code == 422, r.text
    assert any(HAS_NUL in m for m in _messages(r))
    assert fake.calls == []
    assert _count(db_session_factory, ChatMessage) == 0


def test_question_of_only_nul_keeps_its_invisible_message(
    client: TestClient, world: World, chat: Any
) -> None:
    chat("Fake answer [1].")
    r = client.post(f"/api/babies/{world.baby_id}/chat", headers=world.mom, json={"message": "\0"})
    assert r.status_code == 422, r.text
    assert any("invisible" in m for m in _messages(r))


def test_nul_in_baby_name_sleep_notes_and_comment_is_refused(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    babies = _count(db_session_factory, Baby)
    r = client.post(
        "/api/babies", headers=world.mom, json={"name": "a\0b", "timezone": "Asia/Jerusalem"}
    )
    assert r.status_code == 422, r.text
    assert _count(db_session_factory, Baby) == babies

    start = datetime.now().astimezone() - timedelta(days=1)
    sleep = {
        "start_at": start.isoformat(),
        "end_at": (start + timedelta(hours=1)).isoformat(),
        "notes": "slept\0well",
    }
    assert client.post(_sleeps(world), headers=world.mom, json=sleep).status_code == 422
    bulk = client.post(f"{_sleeps(world)}/bulk", headers=world.mom, json={"rows": [sleep]})
    assert bulk.status_code == 422
    assert _count(db_session_factory, SleepSession) == 0

    r = client.post(
        f"/api/babies/{world.baby_id}/comments", headers=world.mom, json={"body": "hi\0"}
    )
    assert r.status_code == 422, r.text
    assert _count(db_session_factory, Comment) == 0

    r = client.patch("/api/me", headers=world.mom, json={"display_name": "M\0m"})
    assert r.status_code == 422, r.text


def _mentions_str(annotation: Any) -> bool:
    return annotation is str or any(_mentions_str(a) for a in typing.get_args(annotation))


def _models_in(annotation: Any) -> list[type[BaseModel]]:
    if inspect.isclass(annotation) and issubclass(annotation, BaseModel):
        return [annotation]
    return [m for a in typing.get_args(annotation) for m in _models_in(a)]


def _request_text_fields() -> list[tuple[str, Any]]:
    """Every text field of every request body the API accepts, nested models included."""
    seen: set[type[BaseModel]] = set()
    todo: list[type[BaseModel]] = []
    for router in API_ROUTERS:
        for route in router.routes:
            if isinstance(route, APIRoute):
                for param in route.dependant.body_params:
                    todo += _models_in(param.field_info.annotation)
    found = []
    while todo:
        model = todo.pop()
        if model in seen:
            continue
        seen.add(model)
        for name, field in model.model_fields.items():
            todo += _models_in(field.annotation)
            if _mentions_str(field.annotation):
                # The field's type plus its Field(...) constraints, as Pydantic checks them.
                kind: Any = field.annotation
                if field.metadata:
                    kind = typing.Annotated[(kind, *field.metadata)]
                found.append((f"{model.__name__}.{name}", kind))
    return found


@pytest.mark.parametrize(
    ("bad", "message"),
    [("a\0b", "NUL character"), ("a\ud800b", "lone UTF-16 surrogate|valid string")],
)
def test_every_request_text_field_refuses_bad_text(bad: str, message: str) -> None:
    """Guards new fields: any text a client sends must go through ``schemas.check_text``.

    A lone surrogate is refused by Pydantic's own string check in some fields ("valid string")
    and by ``check_text`` in the others; either is a 422."""
    fields = _request_text_fields()
    names = {name for name, _ in fields}
    assert {
        "ChatAsk.message",
        "BabyCreate.name",
        "SleepBulkRow.notes",
        "MeUpdate.display_name",
    } <= names
    for name, annotation in fields:
        # Not pytest.raises: its failure wouldn't say which field let the text through.
        try:
            TypeAdapter(annotation).validate_python(bad)
        except ValidationError as e:
            if not re.search(message, str(e)):
                pytest.fail(f"{name} refused {bad!r} with an unexpected error: {e}")
        else:
            pytest.fail(f"{name} accepted {bad!r}")


# The year check on each body that carries a sleep time, with a 1999 time (which converts to
# UTC without overflowing, so only the year check refuses it). Every request is otherwise
# fine or fails later, so the answer must name the year to pass.
NINETEEN_99 = "1999-12-31T21:00:00+02:00"


def _made_sleep(client: TestClient, world: World) -> str:
    start = datetime.now().astimezone() - timedelta(days=1)
    made = client.post(
        _sleeps(world),
        headers=world.mom,
        json={"start_at": start.isoformat(), "end_at": (start + timedelta(hours=1)).isoformat()},
    )
    assert made.status_code == 201, made.text
    sleep_id: str = made.json()["id"]
    return sleep_id


@pytest.mark.parametrize("field", ["start_at", "end_at"])
def test_editing_to_1999_is_refused(client: TestClient, world: World, field: str) -> None:
    sleep_id = _made_sleep(client, world)
    r = client.patch(f"{_sleeps(world)}/{sleep_id}", headers=world.mom, json={field: NINETEEN_99})
    assert r.status_code == 422, r.text
    assert any(TOO_EARLY in m for m in _messages(r))


def test_waking_in_1999_is_refused(client: TestClient, world: World) -> None:
    assert client.post(f"{_sleeps(world)}/start", headers=world.mom).status_code == 201
    r = client.post(f"{_sleeps(world)}/stop", headers=world.mom, json={"at": NINETEEN_99})
    assert r.status_code == 422, r.text
    assert any(TOO_EARLY in m for m in _messages(r))


def test_starting_in_1999_is_refused(client: TestClient, world: World) -> None:
    r = client.post(f"{_sleeps(world)}/start", headers=world.mom, json={"at": NINETEEN_99})
    assert r.status_code == 422, r.text
    assert any(TOO_EARLY in m for m in _messages(r))


def test_review_woke_at_in_1999_is_refused(client: TestClient, world: World) -> None:
    sleep_id = _made_sleep(client, world)
    body = {"sleep_id": sleep_id, "answer": "woke_at", "woke_at": NINETEEN_99}
    r = client.post(f"{_sleeps(world)}/prompt/review", headers=world.mom, json=body)
    assert r.status_code == 422, r.text
    assert any(TOO_EARLY in m for m in _messages(r))


# ---------- #145 in optional text fields (QA on #233) ----------

# A lone surrogate in the raw JSON body, for the fields typed ``Text | None``: Pydantic let it
# through there, and the database write failed (500).
SURROGATE_NOTES = b'"notes": "slept \\ud800 well"'


def _raw(client: TestClient, method: str, url: str, world: World, body: bytes) -> Any:
    return client.request(
        method, url, content=body, headers={**world.mom, "Content-Type": "application/json"}
    )


def test_lone_surrogate_in_display_name_is_422(client: TestClient, world: World) -> None:
    r = _raw(client, "PATCH", "/api/me", world, b'{"display_name": "x\\ud800"}')
    assert r.status_code == 422, r.text
    assert any("surrogate" in m for m in _messages(r))


def test_lone_surrogate_in_sleep_notes_is_422(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    start = datetime.now().astimezone() - timedelta(days=1)
    times = (
        f'"start_at": "{start.isoformat()}", "end_at": "{(start + timedelta(hours=1)).isoformat()}"'
    )
    manual = _raw(
        client,
        "POST",
        _sleeps(world),
        world,
        b"{" + times.encode() + b", " + SURROGATE_NOTES + b"}",
    )
    assert manual.status_code == 422, manual.text
    bulk_body = b'{"rows": [{' + times.encode() + b", " + SURROGATE_NOTES + b"}]}"
    bulk = _raw(client, "POST", f"{_sleeps(world)}/bulk", world, bulk_body)
    assert bulk.status_code == 422, bulk.text
    assert _count(db_session_factory, SleepSession) == 0

    sleep_id = _made_sleep(client, world)
    edit = _raw(
        client, "PATCH", f"{_sleeps(world)}/{sleep_id}", world, b"{" + SURROGATE_NOTES + b"}"
    )
    assert edit.status_code == 422, edit.text
    started = _raw(client, "POST", f"{_sleeps(world)}/start", world, b"{" + SURROGATE_NOTES + b"}")
    assert started.status_code == 422, started.text


def test_raw_utf8_surrogate_bytes_in_notes_are_422(client: TestClient, world: World) -> None:
    """The bytes ED A0 80 (U+D800 written as UTF-8, which UTF-8 doesn't allow)."""
    start = datetime.now().astimezone() - timedelta(days=1)
    body = (
        f'{{"start_at": "{start.isoformat()}", '
        f'"end_at": "{(start + timedelta(hours=1)).isoformat()}", "notes": "a'
    ).encode() + b'\xed\xa0\x80"}'
    r = _raw(client, "POST", _sleeps(world), world, body)
    assert r.status_code == 422, r.text
